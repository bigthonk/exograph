//! The syntax stage end to end, over real git repositories: three invented repositories
//! that depend on each other are pushed, mirrored and indexed, and the public query
//! functions are asked about them through a `RepoView`.
//!
//! Everything goes through the indexer (`sync_all`): the text stage indexes a content,
//! the syntax stage parses it, links each ref and derives the cross-repository edges.

use std::path::Path;

use exograph::git::testkit::TestRepo;
use exograph::mcp::types::SymbolEdge;
use exograph::store::testkit::TestRoot;
use exograph::store::{self, Catalog, RepoView, Root, Shard, SyncOptions, sync_all};
use exograph::syntax::{self, SymbolQuery};
use rusqlite::Connection;

const CORE: &str = "example.test/acme/pricing-core";
const PAYMENTS: &str = "example.test/acme/payments";
const WEB: &str = "example.test/acme/web";

const CLIENT_RS_V1: &str = r#"use crate::round::round;

/// A client for price lookups.
pub struct PricingClient {
    pub base: u32,
}

impl PricingClient {
    pub fn new(base: u32) -> Self {
        PricingClient { base }
    }

    /// The price of one unit, in cents.
    pub fn price(&self) -> u32 {
        round(self.base)
    }
}
"#;

const CLIENT_RS_V2: &str = r#"use crate::round::round;

/// A client for price lookups.
pub struct PricingClient {
    pub base: u32,
}

impl PricingClient {
    pub fn new(base: u32) -> Self {
        PricingClient { base }
    }

    /// The price of one unit, in cents.
    pub fn price(&self) -> u32 {
        round(self.base)
    }

    /// The price after a discount in percent.
    pub fn discounted(&self, percent: u32) -> u32 {
        round(self.price() * (100 - percent) / 100)
    }
}
"#;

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

fn audit(units: u32) {}

fn main() {
    let client = PricingClient::new(105);
    audit(3);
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

const QUOTE_TS: &str = r#"import { quote } from "@acme/pricing-client";

// Shows one quote.
export function showQuote(sku: string): string {
  return `${sku}: ${quote(sku)}`;
}

export class QuoteView {
  constructor(private sku: string) {}

  render(): string {
    return showQuote(this.sku);
  }
}
"#;

const APP_JS: &str = r#"const { QuoteView } = require("./quote");

async function main(id) {
  await fetch(`/v1/payments/${id}`);
  return new QuoteView("sku-1").render();
}

module.exports = { main };
"#;

const CART_TS: &str = r#"import { showQuote } from "./quote";

export function showCart(skus: string[]): string[] {
  return skus.map((sku) => showQuote(sku));
}
"#;

struct Origins {
    core: TestRepo,
    payments: TestRepo,
    web: TestRepo,
}

fn first_push(dir: &Path) -> Origins {
    let mut core = TestRepo::init(dir.join("pricing-core"));
    core.write(
        "Cargo.toml",
        "[package]\nname = \"pricing-core\"\nversion = \"0.1.0\"\nedition = \"2021\"\n",
    );
    core.write("src/lib.rs", "pub mod client;\npub mod round;\n");
    core.write("src/client.rs", CLIENT_RS_V1);
    core.write(
        "src/round.rs",
        "/// Rounds down to a multiple of ten.\npub fn round(value: u32) -> u32 {\n    value / 10 * 10\n}\n",
    );
    core.write("proto/pricing.proto", PROTO);
    core.write(
        "clients/ts/package.json",
        "{\n  \"name\": \"@acme/pricing-client\",\n  \"version\": \"0.1.0\"\n}\n",
    );
    core.write(
        "clients/ts/src/index.ts",
        "export function quote(sku: string): number {\n  return sku.length * 10;\n}\n",
    );
    core.write("README.md", "# pricing-core\n");
    core.write("logo.png", b"\x89PNG\r\n\x1a\n\x00\x00binary");
    core.commit("Add the pricing client");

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
    payments.commit("Start the payments service");

    let mut web = TestRepo::init(dir.join("web"));
    web.write(
        "package.json",
        "{\n  \"name\": \"@acme/web\",\n  \"main\": \"src/app.js\",\n  \"dependencies\": {\n    \"@acme/pricing-client\": \"^0.1.0\"\n  }\n}\n",
    );
    web.write("src/quote.ts", QUOTE_TS);
    web.write("src/app.js", APP_JS);
    web.commit("Start the web front end");

    Origins {
        core,
        payments,
        web,
    }
}

fn second_push(o: &mut Origins) {
    o.core.write("src/client.rs", CLIENT_RS_V2);
    o.core.commit("Add a discount");
    o.payments.write("src/main.rs", PAYMENTS_MAIN_V2);
    o.payments.commit("Charge the discounted price");
    o.web.write("src/cart.ts", CART_TS);
    o.web.remove("src/app.js");
    o.web.write("src/main.js", APP_JS);
    o.web.write(
        "package.json",
        "{\n  \"name\": \"@acme/web\",\n  \"main\": \"src/main.js\",\n  \"dependencies\": {\n    \"@acme/pricing-client\": \"^0.1.0\"\n  }\n}\n",
    );
    o.web.commit("Add the cart and rename the entry point");
}

fn make_root(dir: &Path, o: &Origins) -> TestRoot {
    TestRoot::new(
        dir,
        &[(CORE, &o.core), (PAYMENTS, &o.payments), (WEB, &o.web)],
    )
}

/// Syncs the root through the real pipeline.
fn sync(t: &TestRoot) {
    let lease = t.lease();
    let report = sync_all(&t.root, &lease, &SyncOptions::default()).unwrap();
    assert!(report.ok(), "{report:?}");
}

fn query(name: &str) -> SymbolQuery {
    SymbolQuery {
        name: name.to_string(),
        path: None,
        kinds: Vec::new(),
        depth: 1,
        limit: 50,
        detailed: false,
    }
}

/// `from-path:line (symbol) -> to-path symbol [kind resolver tier dN]`.
fn show(edges: &[SymbolEdge]) -> Vec<String> {
    edges
        .iter()
        .map(|e| {
            format!(
                "{}:{} ({}) -> {} {} [{} {} {} d{}]",
                e.from.path,
                e.from.lines.unwrap()[0],
                e.from.symbol.as_deref().unwrap_or("-"),
                e.to.path,
                e.to.symbol.as_deref().unwrap_or("-"),
                e.kind,
                e.resolver,
                e.tier,
                e.depth
            )
        })
        .collect()
}

fn xedges(root: &Root) -> Vec<String> {
    let catalog = Catalog::open_ro(root).unwrap();
    let mut stmt = catalog
        .conn
        .prepare(
            "SELECT s.name, d.name, x.kind, x.name, x.src_path, x.src_line, x.dst_path, x.dst_line, x.resolver, x.tier
             FROM xedge x JOIN repo s ON s.id = x.src_repo JOIN repo d ON d.id = x.dst_repo
             ORDER BY s.name, d.name, x.kind, x.name, x.src_path, x.src_line",
        )
        .unwrap();
    stmt.query_map([], |r| {
        Ok(format!(
            "{} -> {} {} {} at {}:{} to {}:{} [{} {}]",
            r.get::<_, String>(0)?.rsplit('/').next().unwrap(),
            r.get::<_, String>(1)?.rsplit('/').next().unwrap(),
            r.get::<_, String>(2)?,
            r.get::<_, String>(3)?,
            r.get::<_, String>(4)?,
            r.get::<_, i64>(5)?,
            r.get::<_, Option<String>>(6)?.unwrap_or_default(),
            r.get::<_, Option<i64>>(7)?.unwrap_or_default(),
            r.get::<_, String>(8)?,
            r.get::<_, i64>(9)?,
        ))
    })
    .unwrap()
    .collect::<rusqlite::Result<_>>()
    .unwrap()
}

#[test]
fn symbols_edges_and_cross_repository_edges_of_real_repositories() {
    let tmp = tempfile::tempdir().unwrap();
    let o = first_push(&tmp.path().join("upstream"));
    let t = make_root(&tmp.path().join("root"), &o);
    sync(&t);

    // ---- pricing-core ----
    let core = RepoView::open(&t.root, CORE).unwrap();
    let head = core.default_head().clone();
    assert_eq!(head.commit, o.core.head());

    let found = syntax::definitions(
        &core,
        &head,
        &SymbolQuery {
            detailed: true,
            ..query("PricingClient")
        },
    )
    .unwrap();
    assert_eq!(found.len(), 1);
    assert_eq!(found[0].loc.repo, CORE);
    assert_eq!(found[0].loc.path, "src/client.rs");
    assert_eq!(found[0].loc.commit, head.commit);
    assert_eq!(found[0].loc.lines, Some([4, 6]));
    assert_eq!(found[0].kind, "struct");
    assert_eq!(
        found[0].signature.as_deref(),
        Some("pub struct PricingClient")
    );
    assert_eq!(found[0].refs, Some(2));

    let outline = syntax::outline(&core, &head, "src/client.rs", true).unwrap();
    let names: Vec<(&str, &str, Option<&str>)> = outline
        .iter()
        .map(|s| {
            (
                s.kind.as_str(),
                s.loc.symbol.as_deref().unwrap(),
                s.parent.as_deref(),
            )
        })
        .collect();
    assert_eq!(
        names,
        [
            ("struct", "PricingClient", None),
            ("field", "PricingClient.base", Some("PricingClient")),
            ("method", "PricingClient.new", Some("PricingClient")),
            ("method", "PricingClient.price", Some("PricingClient")),
        ]
    );
    assert_eq!(
        syntax::outline(&core, &head, "src/nope.rs", false)
            .unwrap_err()
            .code(),
        "not_found"
    );

    // `round` is reached through `use crate::round::round`: tier 2.
    let callers = syntax::callers(
        &core,
        &head,
        &SymbolQuery {
            detailed: true,
            ..query("round")
        },
    )
    .unwrap();
    assert_eq!(
        show(&callers),
        ["src/client.rs:15 (PricingClient.price) -> src/round.rs round [call import 2 d1]"]
    );
    // The line comes from the mirror, verbatim.
    assert_eq!(callers[0].text.as_deref(), Some("        round(self.base)"));
    assert!(!syntax::exhaustive(&callers));

    let references = syntax::references(&core, &head, &query("round")).unwrap();
    assert_eq!(
        show(&references),
        [
            "src/client.rs:1 (-) -> src/round.rs round [import import 2 d1]",
            "src/client.rs:15 (PricingClient.price) -> src/round.rs round [call import 2 d1]",
        ]
    );

    let inside = syntax::enclosing_symbol(&core, &head, "src/round.rs", 3)
        .unwrap()
        .unwrap();
    assert_eq!(inside.symbol, "round");
    assert_eq!((inside.refs, inside.tier), (2, Some(2)));
    assert_eq!(
        inside.signature.as_deref(),
        Some("pub fn round(value: u32) -> u32")
    );
    let span = syntax::symbols_in_span(&core, &head, "src/client.rs", [8, 12], false).unwrap();
    let names: Vec<&str> = span
        .iter()
        .map(|s| s.loc.symbol.as_deref().unwrap())
        .collect();
    assert_eq!(names, ["PricingClient.new"]);

    let languages = syntax::languages(&core, &head, None).unwrap();
    let names: Vec<&str> = languages.iter().map(|l| l.lang.as_str()).collect();
    assert_eq!(names, ["rust", "typescript"]);
    let manifests: Vec<String> = syntax::manifests(&core, &head, None)
        .unwrap()
        .into_iter()
        .map(|l| l.path)
        .collect();
    assert_eq!(manifests, ["Cargo.toml", "clients/ts/package.json"]);
    let routes = syntax::routes(&core, &head, None).unwrap();
    assert_eq!(routes.len(), 1);
    assert_eq!(routes[0].name, "pricing.Pricing/Quote");
    assert_eq!(routes[0].loc.path, "proto/pricing.proto");
    assert_eq!(routes[0].loc.lines, Some([6, 6]));
    let top = syntax::top_modules(&core, &head, None, 5).unwrap();
    assert_eq!(top[0].path, "src/round.rs");
    assert_eq!(top[0].in_degree, 1);

    // ---- payments ----
    let payments = RepoView::open(&t.root, PAYMENTS).unwrap();
    let head = payments.default_head().clone();
    let callees = syntax::callees(
        &payments,
        &head,
        &SymbolQuery {
            depth: 3,
            ..query("main")
        },
    )
    .unwrap();
    // `PricingClient` lives in another repository: this shard has no edge to it.
    assert_eq!(
        show(&callees),
        ["src/main.rs:9 (main) -> src/main.rs total [call unique-name 3 d1]"]
    );
    let entries: Vec<(String, Option<String>)> = syntax::entry_points(&payments, &head, None)
        .unwrap()
        .into_iter()
        .map(|l| (l.path, l.symbol))
        .collect();
    assert_eq!(
        entries,
        [("src/main.rs".to_string(), Some("main".to_string()))]
    );
    let routes: Vec<(String, Option<String>, u32)> = syntax::routes(&payments, &head, None)
        .unwrap()
        .into_iter()
        .map(|r| (r.name, r.method, r.loc.lines.unwrap()[0]))
        .collect();
    assert_eq!(
        routes,
        [
            ("/v1/payments".to_string(), Some("POST".to_string()), 7),
            ("/v1/payments/{}".to_string(), Some("GET".to_string()), 10),
        ]
    );

    // ---- web ----
    let web = RepoView::open(&t.root, WEB).unwrap();
    let head = web.default_head().clone();
    let callers = syntax::callers(
        &web,
        &head,
        &SymbolQuery {
            depth: 3,
            ..query("showQuote")
        },
    )
    .unwrap();
    assert_eq!(
        show(&callers),
        [
            "src/quote.ts:12 (QuoteView.render) -> src/quote.ts showQuote [call unique-name 3 d1]",
            "src/app.js:5 (main) -> src/quote.ts QuoteView.render [call unique-name 3 d2]",
        ]
    );
    let entries: Vec<(String, Option<String>)> = syntax::entry_points(&web, &head, None)
        .unwrap()
        .into_iter()
        .map(|l| (l.path, l.symbol))
        .collect();
    assert_eq!(
        entries,
        [
            ("src/app.js".to_string(), None),
            ("src/app.js".to_string(), Some("main".to_string())),
        ]
    );
    let languages = syntax::languages(&web, &head, Some("src")).unwrap();
    let names: Vec<&str> = languages.iter().map(|l| l.lang.as_str()).collect();
    assert_eq!(names, ["typescript", "javascript"]);

    // ---- between the repositories ----
    assert_eq!(
        xedges(&t.root),
        [
            "payments -> pricing-core package pricing-core at Cargo.toml:6 to Cargo.toml:2 [manifest 1]",
            "payments -> pricing-core schema pricing.Pricing at api/gateway.proto:3 to proto/pricing.proto:6 [proto 2]",
            "web -> payments route /v1/payments/{} at src/app.js:4 to openapi.yaml:10 [route-literal 4]",
            "web -> pricing-core package @acme/pricing-client at package.json:5 to clients/ts/package.json:2 [manifest 1]",
        ]
    );
}

/// Every row the syntax stage writes, keyed by what is true in git and not by row ids.
fn dump(root: &Root) -> Vec<String> {
    let mut out = Vec::new();
    for repo in &root.config.repos {
        let shard = Shard::open_ro(root, &repo.id).unwrap();
        let conn = &shard.conn;
        for table in ["sym", "ref", "dep", "api"] {
            let sql = format!(
                "SELECT quote(b.oid), t.* FROM {table} t JOIN blob b ON b.id = t.blob_id
                 ORDER BY b.oid, t.local_id"
            );
            // Column 1 of `t.*` is the blob's row id.
            out.extend(
                rows(conn, &sql, &[1])
                    .into_iter()
                    .map(|r| format!("{} {table} {r}", repo.id)),
            );
        }
        out.extend(
            rows(
                conn,
                "SELECT quote(oid), lang, parse FROM blob ORDER BY oid",
                &[],
            )
            .into_iter()
            .map(|r| format!("{} blob {r}", repo.id)),
        );
        out.extend(
            rows(
                conn,
                "SELECT h.ref_name, st.path, e.src_ref, dt.path, e.dst_sym, e.kind, e.resolver, e.tier
                 FROM edge e JOIN head h ON h.ref_id = e.ref_id
                 JOIN tree st ON st.id = e.src_tree JOIN tree dt ON dt.id = e.dst_tree
                 ORDER BY 1, 2, 3, 4, 5",
                &[],
            )
            .into_iter()
            .map(|r| format!("{} edge {r}", repo.id)),
        );
    }
    out.extend(xedges(root).into_iter().map(|r| format!("xedge {r}")));
    out
}

fn rows(conn: &Connection, sql: &str, skip: &[usize]) -> Vec<String> {
    let mut stmt = conn.prepare(sql).unwrap();
    let columns = stmt.column_count();
    stmt.query_map([], |row| {
        Ok((0..columns)
            .filter(|i| !skip.contains(i))
            .map(|i| format!("{:?}", row.get_ref(i).unwrap()))
            .collect::<Vec<_>>()
            .join("|"))
    })
    .unwrap()
    .collect::<rusqlite::Result<_>>()
    .unwrap()
}

#[test]
fn an_index_that_followed_a_push_equals_one_built_from_scratch() {
    let tmp = tempfile::tempdir().unwrap();
    let mut o = first_push(&tmp.path().join("upstream"));
    let followed = make_root(&tmp.path().join("followed"), &o);
    sync(&followed);
    let before = dump(&followed.root);
    assert!(before.iter().any(|r| r.contains(" sym ")));
    assert!(before.iter().any(|r| r.contains(" edge ")));
    // Syncing again with nothing new changes nothing.
    sync(&followed);
    assert_eq!(dump(&followed.root), before);

    second_push(&mut o);
    sync(&followed);
    let after = dump(&followed.root);
    assert_ne!(after, before);

    let scratch = make_root(&tmp.path().join("scratch"), &o);
    sync(&scratch);
    let fresh = dump(&scratch.root);
    assert_eq!(after.len(), fresh.len());
    for (a, b) in after.iter().zip(&fresh) {
        assert_eq!(a, b);
    }

    // Delete the index and rebuild: the same rows again, and the same answers.
    std::fs::remove_dir_all(followed.root.index_dir()).unwrap();
    sync(&followed);
    assert_eq!(dump(&followed.root), fresh);

    // What the second push changed is visible.
    let payments = RepoView::open(&followed.root, PAYMENTS).unwrap();
    let head = payments.default_head().clone();
    let callees = syntax::callees(&payments, &head, &query("main")).unwrap();
    assert_eq!(
        show(&callees),
        [
            "src/main.rs:11 (main) -> src/main.rs audit [call unique-name 3 d1]",
            "src/main.rs:12 (main) -> src/main.rs total [call unique-name 3 d1]",
        ]
    );
    let core = RepoView::open(&followed.root, CORE).unwrap();
    let head = core.default_head().clone();
    let callers = syntax::callers(
        &core,
        &head,
        &SymbolQuery {
            depth: 2,
            ..query("round")
        },
    )
    .unwrap();
    assert_eq!(
        show(&callers),
        [
            "src/client.rs:15 (PricingClient.price) -> src/round.rs round [call import 2 d1]",
            "src/client.rs:20 (PricingClient.discounted) -> src/round.rs round [call import 2 d1]",
            "src/client.rs:20 (PricingClient.discounted) -> src/client.rs PricingClient.price [call unique-name 3 d2]",
        ]
    );
    let web = RepoView::open(&followed.root, WEB).unwrap();
    let head = web.default_head().clone();
    let entries: Vec<String> = syntax::entry_points(&web, &head, None)
        .unwrap()
        .into_iter()
        .map(|l| l.path)
        .collect();
    assert_eq!(entries, ["src/main.js", "src/main.js"]);
    assert!(
        xedges(&followed.root)
            .contains(&"web -> payments route /v1/payments/{} at src/main.js:4 to openapi.yaml:10 [route-literal 4]".to_string())
    );
}

/// The `api` rows and the dependency scope of the content at `path` in the first repo.
fn read_as(root: &Root, path: &str) -> (Vec<String>, Vec<String>) {
    let shard = Shard::open_ro(root, &root.config.repos[0].id).unwrap();
    let id: i64 = shard
        .conn
        .query_row("SELECT blob_id FROM tree WHERE path = ?1", [path], |r| {
            r.get(0)
        })
        .unwrap();
    let texts = |sql: &str| -> Vec<String> {
        let mut stmt = shard.conn.prepare(sql).unwrap();
        stmt.query_map([id], |r| r.get::<_, String>(0))
            .unwrap()
            .collect::<rusqlite::Result<_>>()
            .unwrap()
    };
    (
        texts(
            "SELECT kind || ' ' || name || ' ' || source FROM api WHERE blob_id = ?1 ORDER BY local_id",
        ),
        texts("SELECT package || ' ' || scope FROM dep WHERE blob_id = ?1 ORDER BY local_id"),
    )
}

/// Pins `docs/ASSUMPTIONS.md`, "A file content's facts come from the first path it is
/// seen at": a content keeps the rows it was given at its first path, even after it
/// moves to a path that reads it differently. So an index that followed the move
/// differs from one built from scratch: a proto moved to `.txt` keeps its `api` rows,
/// and a `requirements.txt` moved to `requirements-dev.txt` keeps scope `runtime`.
/// (`rattle/rust/crates/exo_code` and its Rattle port compare how the path reads a
/// content before they reuse its record, and have no such difference.)
#[test]
fn a_moved_content_keeps_the_rows_of_its_first_path() {
    const REQUIREMENTS: &str = "pytest==8.0\n";
    let tmp = tempfile::tempdir().unwrap();
    let mut repo = TestRepo::init(tmp.path().join("upstream"));
    repo.write("proto/pricing.proto", PROTO);
    repo.write("requirements.txt", REQUIREMENTS);
    repo.commit("A proto and the requirements");
    let followed = TestRoot::new(tmp.path().join("followed"), &[(CORE, &repo)]);
    sync(&followed);
    let proto_rows = vec!["rpc pricing.Pricing/Quote proto".to_string()];
    let runtime = vec!["pytest runtime".to_string()];
    let dev = vec!["pytest dev".to_string()];
    assert_eq!(read_as(&followed.root, "proto/pricing.proto").0, proto_rows);
    assert_eq!(read_as(&followed.root, "requirements.txt").1, runtime);

    repo.remove("proto/pricing.proto");
    repo.remove("requirements.txt");
    repo.write("notes/pricing.txt", PROTO);
    repo.write("requirements-dev.txt", REQUIREMENTS);
    repo.commit("Move both where they read differently");
    sync(&followed);
    let scratch = TestRoot::new(tmp.path().join("scratch"), &[(CORE, &repo)]);
    sync(&scratch);

    // The index that followed the move keeps the first path's rows.
    assert_eq!(read_as(&followed.root, "notes/pricing.txt").0, proto_rows);
    assert_eq!(read_as(&followed.root, "requirements-dev.txt").1, runtime);
    // One built from scratch reads the contents at their new paths.
    assert_eq!(
        read_as(&scratch.root, "notes/pricing.txt").0,
        Vec::<String>::new()
    );
    assert_eq!(read_as(&scratch.root, "requirements-dev.txt").1, dev);

    // Rebuilding the followed index gives the scratch rows.
    std::fs::remove_dir_all(followed.root.index_dir()).unwrap();
    sync(&followed);
    for path in ["notes/pricing.txt", "requirements-dev.txt"] {
        assert_eq!(read_as(&followed.root, path), read_as(&scratch.root, path));
    }
}

/// A minified bundle: `n` small functions that call each other, on one line.
fn minified(n: usize, salt: &str) -> String {
    let mut out = String::from("\"use strict\";");
    for i in 0..n {
        out.push_str(&format!(
            "function a{i}(b,c){{return b{salt}+(c?a{}(b,c-1):0)}}",
            i.saturating_sub(1)
        ));
    }
    out.push_str("module.exports={a0};\n");
    out
}

/// The same bundle with a line break before a `function` wherever the line would pass
/// `width` bytes, as some minifiers wrap.
fn wrapped(bundle: &str, width: usize) -> String {
    let mut out = String::new();
    let mut line = 0;
    for (i, piece) in bundle.trim_end().split("function").enumerate() {
        let piece = if i == 0 {
            piece.to_string()
        } else {
            format!("function{piece}")
        };
        if line > 0 && line + piece.len() > width {
            out.push('\n');
            line = 0;
        }
        line += piece.len();
        out.push_str(&piece);
    }
    out.push('\n');
    out
}

/// `path parse syms refs` for every file at the default head, and `touch path n` for
/// every `symkey` path with its `sym_touch` count: what a minified file must not add to.
fn symbol_rows(root: &Root, repo: &str) -> Vec<String> {
    let shard = Shard::open_ro(root, repo).unwrap();
    let mut stmt = shard
        .conn
        .prepare(
            "SELECT t.path, b.parse,
                    (SELECT count(*) FROM sym s WHERE s.blob_id = b.id),
                    (SELECT count(*) FROM ref r WHERE r.blob_id = b.id)
             FROM tree t JOIN blob b ON b.id = t.blob_id
             UNION ALL
             SELECT 'touch', k.path, count(*), 0
             FROM symkey k JOIN sym_touch t ON t.key_id = k.id GROUP BY k.path
             ORDER BY 1, 2",
        )
        .unwrap();
    stmt.query_map([], |r| {
        Ok(format!(
            "{} {} {} {}",
            r.get::<_, String>(0)?,
            r.get::<_, String>(1)?,
            r.get::<_, i64>(2)?,
            r.get::<_, i64>(3)?
        ))
    })
    .unwrap()
    .collect::<rusqlite::Result<_>>()
    .unwrap()
}

#[test]
fn files_with_very_long_lines_have_no_symbols_in_any_version() {
    const BUNDLES: &str = "example.test/acme/bundles";
    let tmp = tempfile::tempdir().unwrap();
    let mut repo = TestRepo::init(tmp.path().join("upstream"));
    let one_line = minified(200, "");
    assert!(one_line.len() > 4096 && one_line.lines().count() == 1);
    let narrow = wrapped(&minified(200, "+1"), 500);
    assert!(narrow.lines().all(|l| l.len() <= 500) && narrow.len() > 4096);
    // A short file with one long string is still source.
    let long_string = format!(
        "export const banner = \"{}\";\nexport function greet() {{ return banner; }}\n",
        "x".repeat(3000)
    );
    repo.write("dist/app.min.js", &one_line);
    repo.write("dist/app.wrapped.js", &narrow);
    repo.write("src/banner.ts", &long_string);
    repo.write("src/util.js", "function helper(x) { return x + 1; }\n");
    repo.commit("Build the bundles");
    repo.write("dist/app.min.js", minified(201, ""));
    repo.write("dist/app.wrapped.js", wrapped(&minified(201, "+1"), 500));
    repo.write(
        "src/util.js",
        "function helper(x) { return x + 2; }\nfunction other() { return helper(1); }\n",
    );
    repo.commit("Rebuild the bundles");

    let t = TestRoot::new(tmp.path().join("root"), &[(BUNDLES, &repo)]);
    sync(&t);
    let rows = symbol_rows(&t.root, BUNDLES);
    assert_eq!(
        rows,
        [
            "dist/app.min.js failed 0 0",
            "dist/app.wrapped.js failed 0 0",
            "src/banner.ts ok 2 0",
            "src/util.js ok 2 1",
            "touch src/banner.ts 2 0",
            "touch src/util.js 3 0",
        ]
    );
    // The bundles are still text: they keep their text index.
    let shard = Shard::open_ro(&t.root, BUNDLES).unwrap();
    let texts: i64 = shard
        .conn
        .query_row(
            "SELECT count(*) FROM tree t JOIN blob b ON b.id = t.blob_id
             WHERE t.path LIKE 'dist/%' AND b.text = 1 AND b.lang = 'javascript'",
            [],
            |r| r.get(0),
        )
        .unwrap();
    assert_eq!(texts, 2);
    drop(shard);

    // Delete the index and rebuild: the same rows.
    let all = dump(&t.root);
    std::fs::remove_dir_all(t.root.index_dir()).unwrap();
    sync(&t);
    assert_eq!(symbol_rows(&t.root, BUNDLES), rows);
    assert_eq!(dump(&t.root), all);
}

/// Not a check: a measurement, run by hand with
/// `cargo test --release --test syntax -- --ignored --nocapture`.
///
/// A synthetic repository of 3000 Rust files in 60 directories is parsed and linked in
/// an in-memory shard. Each file defines a struct with three methods and two functions
/// and calls into its neighbours through `use` paths, by a unique name, and by a name
/// every directory defines.
#[test]
#[ignore = "a measurement, not a check"]
fn measure_parse_and_relink_of_three_thousand_files() {
    use exograph::store::NewBlob;
    use exograph::util::{Oid, sha256};
    use std::time::Instant;

    let conn = Connection::open_in_memory().unwrap();
    conn.execute_batch(store::db::SHARD_SQL).unwrap();
    conn.execute(
        "INSERT INTO head VALUES (1, 'refs/heads/main', x'aa', 0)",
        [],
    )
    .unwrap();
    let (dirs, per_dir) = (60usize, 50usize);
    let mut files: Vec<(String, String)> = vec![(
        "Cargo.toml".to_string(),
        "[package]\nname = \"big\"\nversion = \"0.1.0\"\n".to_string(),
    )];
    let mut lib = String::new();
    for d in 0..dirs {
        lib.push_str(&format!("pub mod d{d};\n"));
        let mut module = String::new();
        for f in 0..per_dir {
            module.push_str(&format!("pub mod f{f};\n"));
            let next = (f + 1) % per_dir;
            let other = (d + 1) % dirs;
            files.push((
                format!("src/d{d}/f{f}.rs"),
                format!(
                    "use crate::d{d}::f{next}::step_{d}_{next};\nuse crate::d{other}::f{f}::Thing{other}x{f};\n\n\
                     /// A thing.\npub struct Thing{d}x{f} {{\n    pub value: u32,\n}}\n\n\
                     impl Thing{d}x{f} {{\n    pub fn new(value: u32) -> Self {{\n        Thing{d}x{f} {{ value }}\n    }}\n\n\
                     pub fn get(&self) -> u32 {{\n        self.scaled() + step_{d}_{next}(self.value)\n    }}\n\n\
                     fn scaled(&self) -> u32 {{\n        helper(self.value) * 2\n    }}\n}}\n\n\
                     pub fn step_{d}_{f}(value: u32) -> u32 {{\n    let other = Thing{other}x{f}::new(value);\n    other.get() + unique_{d}_{f}(value)\n}}\n\n\
                     fn unique_{d}_{f}(value: u32) -> u32 {{\n    println!(\"{{}}\", helper(value));\n    value\n}}\n\n\
                     fn helper(value: u32) -> u32 {{\n    value + 1\n}}\n"
                ),
            ));
        }
        files.push((format!("src/d{d}/mod.rs"), module));
    }
    files.push(("src/lib.rs".to_string(), lib));
    files.sort();
    let bytes: usize = files.iter().map(|(_, c)| c.len()).sum();

    let started = Instant::now();
    for (path, content) in &files {
        let oid = Oid::from_bytes(&sha256(format!("{path}\0{content}").as_bytes())[..20]).unwrap();
        let blob = store::insert_blob(
            &conn,
            &NewBlob {
                oid,
                lang: None,
                bytes: content.len() as u64,
                lines: content.lines().count() as u64,
                text: true,
                parse: "none",
            },
        )
        .unwrap();
        syntax::index_blob(&conn, blob, path, content.as_bytes()).unwrap();
        conn.execute(
            "INSERT INTO tree (ref_id, path, blob_id, mode) VALUES (1, ?1, ?2, 33188)",
            (path, blob),
        )
        .unwrap();
    }
    let parse = started.elapsed();
    let count = |sql: &str| -> i64 { conn.query_row(sql, [], |r| r.get(0)).unwrap() };
    let (syms, refs) = (
        count("SELECT count(*) FROM sym"),
        count("SELECT count(*) FROM ref"),
    );

    let mut link_times = Vec::new();
    let mut edges = 0;
    for _ in 0..3 {
        conn.execute("DELETE FROM edge", []).unwrap();
        let started = Instant::now();
        edges = syntax::link(&conn, 1).unwrap().edges;
        link_times.push(started.elapsed());
    }
    let by_resolver: Vec<(String, i64)> = conn
        .prepare("SELECT resolver, count(*) FROM edge GROUP BY resolver ORDER BY resolver")
        .unwrap()
        .query_map([], |r| Ok((r.get(0)?, r.get(1)?)))
        .unwrap()
        .collect::<rusqlite::Result<_>>()
        .unwrap();
    println!(
        "files={} bytes={bytes} syms={syms} refs={refs} edges={edges} {by_resolver:?}",
        files.len()
    );
    println!(
        "parse and store: {parse:?} ({:.0} files/s); full relink, three runs: {link_times:?}",
        files.len() as f64 / parse.as_secs_f64()
    );
    assert!(edges > 0);
}
