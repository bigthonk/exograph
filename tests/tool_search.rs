//! The `search` tool, driven through `mcp::call_tool` over a real root: two fixture
//! repositories, a small invented vault, and every parameter of the tool.

use exograph::Error;
use exograph::git::testkit::{AUTHOR_EMAIL, AUTHOR_NAME, TestRepo};
use exograph::mcp::types::{Loc, Scope, SearchResult};
use exograph::mcp::{Ctx, call_tool, readset};
use exograph::store::testkit::{self, AGENT, CONFIG_HEAD, PRINCIPAL, TestRoot, wait_for_lease};
use exograph::store::{SyncOptions, sync_all};
use exograph::util::{AuthorFields, Oid, author_id, line_id, parse_rfc3339};
use serde_json::{Value, json};

const PAYMENTS: &str = "example.test/acme/payments";
const WEB: &str = "example.test/acme/web";
const MAIN: &str = "refs/heads/main";

const PRICE_RS_V1: &str = "\
//! Prices for the payments service.

pub struct PricingClient {
    base: u32,
}

impl PricingClient {
    /// The price of one unit.
    pub fn price(&self) -> u32 {
        self.base
    }
}

pub fn quote(client: &PricingClient) -> u32 {
    client.price() * 2
}
";

const PRICE_RS_V2: &str = "\
//! Prices for the payments service.

pub struct PricingClient {
    base: u32,
}

impl PricingClient {
    /// The price of one unit.
    pub fn price(&self) -> u32 {
        round_to_cents(self.base)
    }
}

pub fn round_to_cents(amount: u32) -> u32 {
    amount / 100 * 100
}

pub fn quote(client: &PricingClient) -> u32 {
    client.price() * 2
}
";

const QUOTE_TS: &str = "\
export function showQuote(price: number): string {
  return `Price: ${price}`;
}

export const PRICE_LABEL = 'Price';
";

struct Fixture {
    _tmp: tempfile::TempDir,
    payments: TestRepo,
    #[expect(dead_code, reason = "the web mirror's upstream; no test reads it yet")]
    web: TestRepo,
    t: TestRoot,
    /// The commits of `payments`, oldest first.
    p: [Oid; 3],
    /// The one commit of `web`.
    w: Oid,
    /// The id of the author record in the vault.
    author: String,
}

fn at(time: &str) -> i64 {
    parse_rfc3339(time).unwrap()
}

/// Two repositories and a vault.
///
/// `payments` has three commits on `main` (June, August and October 2026; the second
/// by another author) and a `release` branch at the first. `web` has one commit.
///
/// The notes are in `person/alex`, the vault of the root's one person, which the
/// agent of [`session`] reads. The author record is a version 1 record (contract 7.5):
/// one that a vault carried over from before still holds, and that is read as it is.
fn fixture() -> Fixture {
    let tmp = tempfile::tempdir().unwrap();
    let mut payments = TestRepo::init(tmp.path().join("upstream/payments"));
    payments.set_time(at("2026-06-01T10:00:00Z"));
    payments.write("src/price.rs", PRICE_RS_V1);
    payments.write("README.md", "# Payments\n\nThe price service.\n");
    let p1 =
        payments.commit("Add the price function\n\nThe pricing client returns the base price.");
    payments.branch("release");
    payments.set_time(at("2026-08-15T10:00:00Z"));
    payments.write("src/price.rs", PRICE_RS_V2);
    let p2 = payments.commit_as(
        "Round the price to cents",
        "Grace Fixture",
        "grace@example.test",
    );
    payments.set_time(at("2026-10-20T10:00:00Z"));
    payments.write(
        "docs/rounding.md",
        "# Rounding\n\nAmounts are rounded down.\n",
    );
    let p3 = payments.commit("Document rounding");

    let mut web = TestRepo::init(tmp.path().join("upstream/web"));
    web.set_time(at("2026-07-10T10:00:00Z"));
    web.write("src/quote.ts", QUOTE_TS);
    let w = web.commit("Show the price in the quote view");

    let config = format!(
        "{CONFIG_HEAD}\n[legacy]\nalex = \"human\"\n\n\
         [[repo]]\nurl = {:?}\nid = {PAYMENTS:?}\nrefs = [\"HEAD\", \"release\"]\n\n\
         [[repo]]\nurl = {:?}\nid = {WEB:?}\nrefs = [\"HEAD\"]\n",
        payments.url(),
        web.url()
    );
    let t = TestRoot::with_config(tmp.path().join("root"), &config)
        .in_vault(&format!("person/{PRINCIPAL}"));

    let author = author_id(&AuthorFields {
        kind: "ai",
        principal: PRINCIPAL,
        agent: "claude-code",
        model: Some("anthropic/claude-fable-5-2"),
        model_trust: Some("client-reported"),
        harness: None,
        harness_trust: None,
    });
    t.write_note(
        &format!(".exograph/authors/{author}.md"),
        &format!(
            "---\ntype: author\nid: {author}\nkind: ai\nprincipal: {PRINCIPAL}\nagent: claude-code\n\
             model: anthropic/claude-fable-5-2\nmodel_trust: client-reported\ncreated: 2026-09-01\n---\n"
        ),
    );
    t.write_note(
        "sources/reviews/pricing-review.md",
        "---\ntitle: Pricing review\ntype: meeting\n---\n# Pricing review\n\n\
         m1 Alex: every price lookup goes through the pricing client.\n\
         m2 Alex: the legacy cache is gone.\n",
    );
    t.write_note("projects/pricing.md", &pricing_note(&author, &p1));
    t.write_note(
        "projects/claims.md",
        "# Claims\n\n## Observations\n\n\
         - [fact] Claims are priced with the pricing client #stated (by:alex 2026-09-12) (unsourced - owner fiat, planning 2026-09-12) (2026-09-12)\n",
    );
    Fixture {
        _tmp: tmp,
        payments,
        web,
        t,
        p: [p1, p2, p3],
        w,
        author,
    }
}

fn decision_line(author: &str, p1: &Oid) -> String {
    format!(
        "- [decision] Price lookups go through code://{PAYMENTS}/src/price.rs#PricingClient.price@{p1} #inferred (by:claude-code@{author} 2026-09-02) src:[[Pricing review]] @m1 (2026-09-01)"
    )
}

fn pricing_note(author: &str, p1: &Oid) -> String {
    let decision = decision_line(author, p1);
    let status = format!(
        "- [status] @effective[2026-03-01,2026-07-01) The price came from the legacy cache #stated (by:claude-code@{author} 2026-09-02) src:[[Pricing review]] @m2 (2026-07-01)"
    );
    let fact = "- [fact] The price is kept in cents #stated (by:alex 2026-10-05) (unsourced - owner fiat, review 2026-10-05) (2026-10-05)";
    format!(
        "---\ntitle: Pricing\ntype: project\nderived: true\nauthor: claude-code\n---\n# Pricing\n\n\
         Free text about the price that is not an observation.\n\n\
         ## Observations\n\n{decision}\n{status}\n{fact}\n"
    )
}

fn sync(t: &TestRoot) {
    let lease = wait_for_lease(&t.root);
    let report = sync_all(&t.root, &lease, &SyncOptions::default()).unwrap();
    assert!(report.ok(), "{report:#?}");
}

/// A session of the root's agent acting for its one person: it reads the notes of the
/// fixture, in `person/alex`. A session without a caller would read code and no note.
fn session(t: &TestRoot) -> Ctx {
    let ctx = testkit::open(t.root.clone(), Some(AGENT.to_string()), false).unwrap();
    assert!(ctx.caller.is_some(), "the config lists the agent");
    ctx
}

/// A session without a caller, for a test of code, commits and diffs alone: it reads
/// every repository and no note.
fn code_session(t: &TestRoot) -> Ctx {
    testkit::open(t.root.clone(), None, false).unwrap()
}

/// A synced fixture and a reading session on it.
fn synced() -> (Fixture, Ctx) {
    let f = fixture();
    sync(&f.t);
    let ctx = session(&f.t);
    (f, ctx)
}

fn search(ctx: &mut Ctx, args: Value) -> Value {
    match call_tool(ctx, "search", &args) {
        Ok(value) => value,
        Err(e) => panic!("search {args}: {e}"),
    }
}

fn search_err(ctx: &mut Ctx, args: Value) -> Error {
    match call_tool(ctx, "search", &args) {
        Ok(value) => panic!("search {args} answered {value}"),
        Err(e) => e,
    }
}

impl Fixture {
    /// A short name for a fixture commit.
    fn commit_name(&self, hex: &str) -> String {
        let names = [
            (self.p[0], "p1"),
            (self.p[1], "p2"),
            (self.p[2], "p3"),
            (self.w, "w"),
        ];
        names
            .iter()
            .find(|(oid, _)| oid.to_hex() == hex)
            .map_or_else(|| hex.to_string(), |(_, name)| name.to_string())
    }

    /// One short line per hit: its scope and where it points.
    fn labels(&self, out: &Value) -> Vec<String> {
        hits(out)
            .iter()
            .map(|hit| {
                let loc = &hit["loc"];
                let scope = hit["scope"].as_str().unwrap();
                let short = |repo: &Value| {
                    repo.as_str()
                        .unwrap()
                        .rsplit('/')
                        .next()
                        .unwrap()
                        .to_string()
                };
                if let Some(note) = loc["note"].as_str() {
                    format!("{scope} {note}:{}", loc["lines"][0].as_u64().unwrap_or(0))
                } else if let Some(path) = loc["path"].as_str() {
                    format!(
                        "{scope} {}:{path}:{}@{}",
                        short(&loc["repo"]),
                        loc["lines"][0],
                        self.commit_name(loc["commit"].as_str().unwrap())
                    )
                } else {
                    format!(
                        "{scope} {}@{}",
                        short(&loc["repo"]),
                        self.commit_name(loc["commit"].as_str().unwrap())
                    )
                }
            })
            .collect()
    }

    /// The labels, sorted: for a test about which hits there are, not their order.
    fn set(&self, out: &Value) -> Vec<String> {
        let mut labels = self.labels(out);
        labels.sort();
        labels
    }
}

fn hits(out: &Value) -> &Vec<Value> {
    out["hits"]
        .as_array()
        .unwrap_or_else(|| panic!("no hits in {out}"))
}

fn groups(out: &Value) -> Vec<(String, u64)> {
    assert!(out.get("hits").is_none(), "groups replace hits: {out}");
    out["groups"]
        .as_array()
        .unwrap_or_else(|| panic!("no groups in {out}"))
        .iter()
        .map(|g| {
            (
                g["key"].as_str().unwrap().to_string(),
                g["count"].as_u64().unwrap(),
            )
        })
        .collect()
}

fn skipped(out: &Value) -> Vec<(String, String)> {
    out.get("skipped")
        .and_then(Value::as_array)
        .map(|list| {
            list.iter()
                .map(|s| {
                    (
                        s["scope"].as_str().unwrap().to_string(),
                        s["filter"].as_str().unwrap().to_string(),
                    )
                })
                .collect()
        })
        .unwrap_or_default()
}

fn pair(scope: &str, filter: &str) -> (String, String) {
    (scope.to_string(), filter.to_string())
}

/// What the contract orders equal scores by: repository, path and line. A note has no
/// repository and a commit no path.
fn place(hit: &Value) -> (String, String, u64) {
    let loc = &hit["loc"];
    let text = |key: &str| loc[key].as_str().unwrap_or("").to_string();
    let path = if loc.get("note").is_some() {
        text("note")
    } else {
        text("path")
    };
    (text("repo"), path, loc["lines"][0].as_u64().unwrap_or(0))
}

/// Every response: it deserialises into the contract's type and back to the same JSON,
/// scores are shares of the best of each scope, and the list is in contract order.
fn check_shape(out: &Value) -> SearchResult {
    let typed: SearchResult = serde_json::from_value(out.clone())
        .unwrap_or_else(|e| panic!("{out} is not a SearchResult: {e}"));
    assert_eq!(&serde_json::to_value(&typed).unwrap(), out);
    assert_eq!(
        typed.more,
        typed.cursor.is_some(),
        "a cursor exactly when more follow"
    );
    assert!(
        typed.hits.is_some() != typed.groups.is_some(),
        "hits or groups: {out}"
    );
    if let Some(list) = &typed.hits {
        for hit in list {
            assert!((0.0..=1.0).contains(&hit.score), "{out}");
            match (&hit.loc, hit.scope) {
                (Loc::Code(_), Scope::Code) | (Loc::Note(_), Scope::Notes) => {}
                (Loc::Commit(_), Scope::Commits | Scope::Diffs) => {}
                other => panic!("a hit of the wrong shape: {other:?}"),
            }
        }
        let raw = hits(out);
        for two in raw.windows(2) {
            let (a, b) = (&two[0], &two[1]);
            let (sa, sb) = (a["score"].as_f64().unwrap(), b["score"].as_f64().unwrap());
            assert!(
                sa > sb || (sa == sb && place(a) <= place(b)),
                "out of contract order:\n{a}\n{b}"
            );
        }
    }
    if let Some(list) = &typed.groups {
        for two in list.windows(2) {
            assert!(
                two[0].count > two[1].count
                    || (two[0].count == two[1].count && two[0].key < two[1].key),
                "groups out of contract order: {out}"
            );
        }
    }
    typed
}

fn checked(ctx: &mut Ctx, args: Value) -> Value {
    let out = search(ctx, args);
    check_shape(&out);
    out
}

fn field_of(e: &Error) -> String {
    assert_eq!(e.code(), "invalid_argument", "{e}");
    e.to_json()["error"]["field"].as_str().unwrap().to_string()
}

const ALL_SCOPES: [&str; 4] = ["code", "notes", "commits", "diffs"];

// ---------------------------------------------------------------------------
// The default call, the modes and the scopes
// ---------------------------------------------------------------------------

#[test]
fn the_default_call_merges_code_and_notes() {
    let (f, mut ctx) = synced();
    let out = checked(&mut ctx, json!({"query": "price"}));
    assert_eq!(out["more"], false);
    assert!(out.get("resolved").is_none() && out.get("skipped").is_none());
    assert!(out.get("groups").is_none() && out.get("cursor").is_none());
    assert_eq!(
        f.set(&out),
        [
            "code payments:README.md:3@p3",
            "code payments:src/price.rs:19@p3",
            "code payments:src/price.rs:1@p3",
            "code payments:src/price.rs:8@p3",
            "code payments:src/price.rs:9@p3",
            "code web:src/quote.ts:1@w",
            "code web:src/quote.ts:2@w",
            "code web:src/quote.ts:5@w",
            "notes projects/claims.md:5",
            "notes projects/pricing.md:13",
            "notes projects/pricing.md:14",
            "notes projects/pricing.md:15",
            "notes sources/reviews/pricing-review.md:7",
        ]
    );
    // The best hit of each scope scores 1; among equal scores a note, which has no
    // repository, comes before code, and lines of one note are in line order.
    let labels = f.labels(&out);
    assert_eq!(
        labels[..4],
        [
            "notes projects/pricing.md:13",
            "notes projects/pricing.md:14",
            "notes projects/pricing.md:15",
            "code payments:src/price.rs:9@p3",
        ]
    );
    let scores: Vec<f64> = hits(&out)
        .iter()
        .map(|h| h["score"].as_f64().unwrap())
        .collect();
    assert_eq!(scores[..4], [1.0, 1.0, 1.0, 1.0]);
    assert!(scores[4] < 1.0);
    // Each scope keeps the order its own module gave it.
    let code: Vec<&String> = labels.iter().filter(|l| l.starts_with("code")).collect();
    assert_eq!(
        code[0], "code payments:src/price.rs:9@p3",
        "the definition leads"
    );

    // The syntax decoration of a code hit, and what concise leaves out.
    let definition = &hits(&out)[3];
    assert_eq!(definition["loc"]["symbol"], "PricingClient.price");
    assert_eq!(definition["refs"], 1);
    assert_eq!(definition["tier"], 3);
    let note_line = &hits(&out)[0];
    assert_eq!(
        note_line["loc"]["line_id"],
        line_id(&decision_line(&f.author, &f.p[0]))
    );
    for hit in hits(&out) {
        for key in ["text", "signature", "line", "commit"] {
            assert!(hit.get(key).is_none(), "concise has no {key}: {hit}");
        }
    }
}

#[test]
fn a_note_is_a_hit_by_its_title() {
    let (f, mut ctx) = synced();
    let out = checked(
        &mut ctx,
        json!({"query": "pricing", "scope": ["notes"], "verbosity": "detailed"}),
    );
    // The note as a whole, with no line span, ahead of its own lines.
    assert_eq!(
        f.labels(&out),
        [
            "notes sources/reviews/pricing-review.md:0",
            "notes projects/pricing.md:0",
            "notes sources/reviews/pricing-review.md:2",
            "notes sources/reviews/pricing-review.md:5",
            "notes sources/reviews/pricing-review.md:7",
            "notes projects/pricing.md:13",
            "notes projects/pricing.md:14",
            "notes projects/claims.md:5",
        ]
    );
    let whole = &hits(&out)[0];
    assert_eq!(whole["score"], 1.0);
    assert!(whole["loc"].get("lines").is_none() && whole["loc"].get("line_id").is_none());
    assert!(whole.get("text").is_none() && whole.get("line").is_none());
    assert_eq!(
        hits(&out)[2]["score"],
        0.5,
        "a line of the note counts half its title"
    );
    // A filter on lines leaves only observation lines.
    let out = checked(
        &mut ctx,
        json!({"query": "pricing", "scope": ["notes"], "kind": ["decision", "status"]}),
    );
    assert_eq!(
        f.labels(&out),
        [
            "notes projects/pricing.md:13",
            "notes projects/pricing.md:14"
        ]
    );
    assert_eq!(hits(&out)[0]["score"], 1.0, "now the best of what is left");
}

#[test]
fn every_mode_and_case_sensitivity() {
    let (f, mut ctx) = synced();
    // words: every word somewhere in the file or note, any of them on the line.
    let out = checked(
        &mut ctx,
        json!({"query": "legacy cache", "scope": ALL_SCOPES}),
    );
    assert_eq!(
        f.set(&out),
        [
            "notes projects/pricing.md:14",
            "notes sources/reviews/pricing-review.md:8",
        ]
    );
    let out = checked(
        &mut ctx,
        json!({"query": "round cents", "scope": ["code", "commits"]}),
    );
    assert_eq!(
        f.set(&out),
        [
            "code payments:src/price.rs:10@p3",
            "code payments:src/price.rs:14@p3",
            "commits payments@p2",
        ],
        "the code holds both words as parts of one name; the commit message as words"
    );
    let out = checked(
        &mut ctx,
        json!({"query": "round cents", "scope": ["commits"]}),
    );
    assert_eq!(f.set(&out), ["commits payments@p2"]);

    // literal: an exact substring, brackets and all.
    let out = checked(
        &mut ctx,
        json!({"query": "price() *", "mode": "literal", "scope": ALL_SCOPES}),
    );
    assert_eq!(
        f.set(&out),
        ["code payments:src/price.rs:19@p3", "diffs payments@p1"]
    );

    // regex: line by line.
    let out = checked(
        &mut ctx,
        json!({"query": "^m\\d Alex", "mode": "regex", "scope": ALL_SCOPES}),
    );
    assert_eq!(
        f.set(&out),
        [
            "notes sources/reviews/pricing-review.md:7",
            "notes sources/reviews/pricing-review.md:8",
        ]
    );
    let out = checked(
        &mut ctx,
        json!({"query": "pub fn \\w+\\(", "mode": "regex", "scope": ["code"]}),
    );
    assert_eq!(
        f.set(&out),
        [
            "code payments:src/price.rs:14@p3",
            "code payments:src/price.rs:18@p3",
            "code payments:src/price.rs:9@p3",
        ]
    );
    let err = search_err(&mut ctx, json!({"query": "pub fn (", "mode": "regex"}));
    assert_eq!(field_of(&err), "query");
    assert!(err.to_string().contains("regular expression"), "{err}");
    // The same text is a fine literal, and a fine pair of words.
    checked(&mut ctx, json!({"query": "pub fn (", "mode": "literal"}));
    checked(&mut ctx, json!({"query": "pub fn ("}));

    // case_sensitive.
    let loose = checked(&mut ctx, json!({"query": "PRICE", "scope": ALL_SCOPES}));
    assert_eq!(hits(&loose).len(), 18);
    let strict = checked(
        &mut ctx,
        json!({"query": "PRICE", "scope": ALL_SCOPES, "case_sensitive": true}),
    );
    assert_eq!(f.set(&strict), ["code web:src/quote.ts:5@w", "diffs web@w"]);
    let strict = checked(
        &mut ctx,
        json!({"query": "Price", "mode": "literal", "scope": ["notes"], "case_sensitive": true}),
    );
    assert_eq!(f.set(&strict), ["notes projects/pricing.md:13"]);
}

#[test]
fn every_scope_at_both_verbosity_levels() {
    let (f, mut ctx) = synced();
    let concise = checked(&mut ctx, json!({"query": "price", "scope": ALL_SCOPES}));
    let detailed = checked(
        &mut ctx,
        json!({"query": "price", "scope": ALL_SCOPES, "verbosity": "detailed"}),
    );
    assert_eq!(hits(&concise).len(), 18);
    assert_eq!(
        f.set(&concise)
            .iter()
            .filter(|l| !l.starts_with("code") && !l.starts_with("notes"))
            .collect::<Vec<_>>(),
        [
            "commits payments@p1",
            "commits payments@p2",
            "commits web@w",
            "diffs payments@p1",
            "diffs web@w",
        ]
    );
    // The same hits in the same order with the same scores; detailed only adds fields.
    assert_eq!(f.labels(&concise), f.labels(&detailed));
    for (c, d) in hits(&concise).iter().zip(hits(&detailed)) {
        for key in ["loc", "scope", "score", "refs", "tier"] {
            assert_eq!(c.get(key), d.get(key), "{key}");
        }
        for key in ["text", "signature", "line", "commit"] {
            assert!(c.get(key).is_none(), "concise has no {key}");
        }
        let scope = d["scope"].as_str().unwrap();
        let text: Vec<&str> = d["text"]
            .as_array()
            .map(|lines| lines.iter().map(|l| l.as_str().unwrap()).collect())
            .unwrap_or_default();
        match scope {
            "code" => {
                assert_eq!(text.len(), 1, "one matching line, verbatim");
                assert!(text[0].to_lowercase().contains("price"));
                assert!(d.get("line").is_none() && d.get("commit").is_none());
            }
            "notes" => {
                assert_eq!(text.len(), 1);
                assert!(d.get("signature").is_none() && d.get("commit").is_none());
                if d["loc"].get("line_id").is_some() {
                    // An observation line comes with its parsed form.
                    assert_eq!(d["line"]["loc"], d["loc"]);
                    assert!(d["line"]["author"]["id"].is_string());
                } else {
                    assert!(d.get("line").is_none(), "a line of a source is not parsed");
                }
            }
            _ => {
                assert!(!text.is_empty());
                assert_eq!(d["commit"]["loc"], d["loc"]);
                assert!(d["commit"]["files"].is_array() && d["commit"]["author"].is_object());
                assert!(d.get("signature").is_none() && d.get("line").is_none());
                if scope == "diffs" {
                    assert!(
                        text.iter()
                            .all(|l| l.starts_with('+') || l.starts_with('-'))
                    );
                }
            }
        }
    }
    let by_label = |label: &str| {
        let at = f.labels(&detailed).iter().position(|l| l == label).unwrap();
        hits(&detailed)[at].clone()
    };
    let definition = by_label("code payments:src/price.rs:9@p3");
    assert_eq!(
        definition["text"],
        json!(["    pub fn price(&self) -> u32 {"])
    );
    assert_eq!(definition["signature"], "pub fn price(&self) -> u32");
    let decision = by_label("notes projects/pricing.md:13");
    assert_eq!(decision["text"], json!([decision_line(&f.author, &f.p[0])]));
    assert_eq!(decision["line"]["category"], "decision");
    assert_eq!(decision["line"]["provenance"], "inferred");
    assert_eq!(decision["line"]["author"]["id"], f.author.as_str());
    assert_eq!(decision["line"]["anchors"][0]["drift"], "changed");
    let first = by_label("commits payments@p1");
    assert_eq!(
        first["text"],
        json!([
            "Add the price function",
            "The pricing client returns the base price."
        ])
    );
    assert_eq!(first["commit"]["subject"], "Add the price function");
    assert_eq!(first["commit"]["time"], "2026-06-01T10:00:00Z");
    let diff = by_label("diffs web@w");
    assert_eq!(
        diff["text"],
        json!([
            "+export function showQuote(price: number): string {",
            "+  return `Price: ${price}`;",
            "+export const PRICE_LABEL = 'Price';"
        ])
    );

    // One scope at a time gives that scope's part of the list, scored the same.
    for scope in ALL_SCOPES {
        let one = checked(&mut ctx, json!({"query": "price", "scope": [scope]}));
        let part: Vec<&Value> = hits(&concise)
            .iter()
            .filter(|h| h["scope"] == scope)
            .collect();
        assert_eq!(hits(&one).iter().collect::<Vec<_>>(), part, "{scope}");
        assert!(hits(&one).iter().any(|h| h["score"] == 1.0), "{scope}");
    }
    // The order of `scope` does not matter.
    let turned = checked(
        &mut ctx,
        json!({"query": "price", "scope": ["diffs", "notes", "commits", "code"]}),
    );
    assert_eq!(hits(&turned), hits(&concise));
}

// ---------------------------------------------------------------------------
// Filters
// ---------------------------------------------------------------------------

#[test]
fn repo_and_ref() {
    let (f, mut ctx) = synced();
    let scopes = json!(["code", "commits"]);
    let out = checked(
        &mut ctx,
        json!({"query": "price", "scope": scopes, "repo": [WEB]}),
    );
    assert_eq!(
        f.set(&out),
        [
            "code web:src/quote.ts:1@w",
            "code web:src/quote.ts:2@w",
            "code web:src/quote.ts:5@w",
            "commits web@w",
        ]
    );
    // A glob stays inside one segment; overlapping entries select a repository once.
    let both = checked(
        &mut ctx,
        json!({"query": "price", "scope": scopes, "repo": ["example.test/acme/*", PAYMENTS]}),
    );
    let all = checked(&mut ctx, json!({"query": "price", "scope": scopes}));
    assert_eq!(hits(&both), hits(&all));
    assert_eq!(hits(&all).len(), 11);
    // A glob may match nothing; a plain id that is not configured is an error.
    let none = checked(
        &mut ctx,
        json!({"query": "price", "scope": scopes, "repo": ["example.test/*"]}),
    );
    assert!(hits(&none).is_empty());
    let err = search_err(
        &mut ctx,
        json!({"query": "price", "scope": scopes, "repo": ["example.test/acme/paymnets"]}),
    );
    assert_eq!(err.code(), "not_found");
    // Also when no scope would have used it.
    let err = search_err(
        &mut ctx,
        json!({"query": "price", "scope": ["notes"], "repo": ["example.test/acme/paymnets"]}),
    );
    assert_eq!(err.code(), "not_found");

    // `ref`: the release branch stands at the first commit, and only payments tracks
    // it. A repository that does not track the ref has no hits at it.
    let out = checked(
        &mut ctx,
        json!({"query": "price", "scope": scopes, "ref": "release"}),
    );
    assert_eq!(
        f.set(&out),
        [
            "code payments:README.md:3@p1",
            "code payments:src/price.rs:15@p1",
            "code payments:src/price.rs:1@p1",
            "code payments:src/price.rs:8@p1",
            "code payments:src/price.rs:9@p1",
            "commits payments@p1",
        ]
    );
    let full = checked(
        &mut ctx,
        json!({"query": "price", "scope": scopes, "ref": "refs/heads/release"}),
    );
    assert_eq!(hits(&full), hits(&out));
    let main = checked(
        &mut ctx,
        json!({"query": "price", "scope": scopes, "ref": "main"}),
    );
    assert_eq!(hits(&main), hits(&all));
    let err = search_err(
        &mut ctx,
        json!({"query": "price", "scope": scopes, "ref": "nope"}),
    );
    assert_eq!(err.code(), "not_found");
    assert!(err.to_string().contains("nope"), "{err}");
    let err = search_err(
        &mut ctx,
        json!({"query": "price", "scope": scopes, "ref": "release", "repo": [WEB]}),
    );
    assert_eq!(err.code(), "not_found");

    // Notes have neither a repository nor a ref.
    let out = checked(
        &mut ctx,
        json!({"query": "price", "repo": [WEB], "ref": "main"}),
    );
    assert_eq!(skipped(&out), [pair("notes", "repo"), pair("notes", "ref")]);
    assert!(f.labels(&out).iter().all(|l| l.starts_with("code web:")));
}

#[test]
fn path_lang_and_kind() {
    let (f, mut ctx) = synced();
    // `path` is the repository path, the vault path, or a changed path.
    let out = checked(
        &mut ctx,
        json!({"query": "price", "scope": ALL_SCOPES, "path": "src"}),
    );
    assert_eq!(
        f.set(&out),
        [
            "code payments:src/price.rs:19@p3",
            "code payments:src/price.rs:1@p3",
            "code payments:src/price.rs:8@p3",
            "code payments:src/price.rs:9@p3",
            "code web:src/quote.ts:1@w",
            "code web:src/quote.ts:2@w",
            "code web:src/quote.ts:5@w",
            "commits payments@p1",
            "commits payments@p2",
            "commits web@w",
            "diffs payments@p1",
            "diffs web@w",
        ]
    );
    assert!(out.get("skipped").is_none());
    let out = checked(
        &mut ctx,
        json!({"query": "price", "scope": ALL_SCOPES, "path": "**/*.md"}),
    );
    assert_eq!(
        f.set(&out),
        [
            "code payments:README.md:3@p3",
            "commits payments@p1",
            "diffs payments@p1",
            "notes projects/claims.md:5",
            "notes projects/pricing.md:13",
            "notes projects/pricing.md:14",
            "notes projects/pricing.md:15",
            "notes sources/reviews/pricing-review.md:7",
        ]
    );
    let out = checked(
        &mut ctx,
        json!({"query": "price", "scope": ALL_SCOPES, "path": "sources"}),
    );
    assert_eq!(f.set(&out), ["notes sources/reviews/pricing-review.md:7"]);

    // `lang` is an attribute of code alone.
    let out = checked(
        &mut ctx,
        json!({"query": "price", "scope": ALL_SCOPES, "lang": ["typescript"]}),
    );
    assert_eq!(
        f.set(&out),
        [
            "code web:src/quote.ts:1@w",
            "code web:src/quote.ts:2@w",
            "code web:src/quote.ts:5@w",
        ]
    );
    assert_eq!(
        skipped(&out),
        [
            pair("notes", "lang"),
            pair("commits", "lang"),
            pair("diffs", "lang")
        ]
    );
    let out = checked(
        &mut ctx,
        json!({"query": "price", "lang": ["rust", "typescript"]}),
    );
    assert_eq!(hits(&out).len(), 7, "README.md has no language");
    let out = checked(&mut ctx, json!({"query": "price", "lang": ["cobol"]}));
    assert!(hits(&out).is_empty());

    // `kind`: definitions of that symbol kind in code, lines of that category in notes.
    let out = checked(
        &mut ctx,
        json!({"query": "price", "scope": ALL_SCOPES, "kind": ["method", "fact"]}),
    );
    assert_eq!(
        f.set(&out),
        [
            "code payments:src/price.rs:9@p3",
            "notes projects/claims.md:5",
            "notes projects/pricing.md:15",
        ]
    );
    assert_eq!(
        skipped(&out),
        [pair("commits", "kind"), pair("diffs", "kind")]
    );
    let out = checked(&mut ctx, json!({"query": "price", "kind": ["const"]}));
    assert_eq!(f.set(&out), ["code web:src/quote.ts:5@w"]);
}

#[test]
fn author() {
    let (f, mut ctx) = synced();
    let with = |ctx: &mut Ctx, author: Value| {
        checked(
            ctx,
            json!({"query": "price", "scope": ALL_SCOPES, "author": author}),
        )
    };
    // Code has no author. A commit without an attribution signal is of unknown kind.
    let out = with(&mut ctx, json!({"kind": "human"}));
    assert_eq!(
        f.set(&out),
        ["notes projects/claims.md:5", "notes projects/pricing.md:15"]
    );
    assert_eq!(skipped(&out), [pair("code", "author")]);
    let out = with(&mut ctx, json!({"kind": "unknown"}));
    assert_eq!(
        f.set(&out),
        [
            "commits payments@p1",
            "commits payments@p2",
            "commits web@w",
            "diffs payments@p1",
            "diffs web@w",
        ]
    );
    let out = with(
        &mut ctx,
        json!({"agent": "claude-code", "model": "anthropic/*"}),
    );
    assert_eq!(
        f.set(&out),
        [
            "notes projects/pricing.md:13",
            "notes projects/pricing.md:14"
        ]
    );
    // An author record id and a principal describe note authors.
    let out = with(&mut ctx, json!({"id": f.author}));
    assert_eq!(
        f.set(&out),
        [
            "notes projects/pricing.md:13",
            "notes projects/pricing.md:14"
        ]
    );
    assert_eq!(
        skipped(&out),
        [
            pair("code", "author"),
            pair("commits", "author.id"),
            pair("diffs", "author.id")
        ]
    );
    let out = with(&mut ctx, json!({"principal": PRINCIPAL}));
    assert_eq!(hits(&out).len(), 4, "every observation line of this vault");
    assert_eq!(skipped(&out)[1], pair("commits", "author.principal"));
    // A person is a commit author.
    let out = with(&mut ctx, json!({"person": "Grace Fixture"}));
    assert_eq!(f.set(&out), ["commits payments@p2"]);
    assert_eq!(
        skipped(&out),
        [pair("code", "author"), pair("notes", "author.person")]
    );
    let out = with(&mut ctx, json!({"person": AUTHOR_EMAIL}));
    assert_eq!(hits(&out).len(), 4);
    let out = with(&mut ctx, json!({"person": "nobody"}));
    assert!(hits(&out).is_empty());
}

// ---------------------------------------------------------------------------
// since, until, as_of and `resolved`
// ---------------------------------------------------------------------------

fn resolved(out: &Value) -> Vec<(String, String, String, String)> {
    out.get("resolved")
        .and_then(Value::as_array)
        .map(|list| {
            list.iter()
                .map(|r| {
                    assert!(r["commit_time"].as_str().unwrap().ends_with('Z'));
                    (
                        r["input"].as_str().unwrap().to_string(),
                        r["as"].as_str().unwrap().to_string(),
                        format!(
                            "{} {}",
                            r["repo"].as_str().unwrap(),
                            r["ref"].as_str().unwrap()
                        ),
                        r["commit"].as_str().unwrap().to_string(),
                    )
                })
                .collect()
        })
        .unwrap_or_default()
}

fn entry(input: &str, as_: &str, repo: &str, commit: &Oid) -> (String, String, String, String) {
    (
        input.to_string(),
        as_.to_string(),
        format!("{repo} {MAIN}"),
        commit.to_hex(),
    )
}

#[test]
fn since_and_until() {
    let (f, mut ctx) = synced();
    let [p1, p2, p3] = f.p;
    // Dates: a commit range per repository, and the line's own date for notes.
    let out = checked(
        &mut ctx,
        json!({"query": "price", "scope": ALL_SCOPES, "since": "2026-07-01", "until": "2026-09-30"}),
    );
    assert_eq!(
        f.set(&out),
        [
            "commits payments@p2",
            "commits web@w",
            "diffs web@w",
            "notes projects/claims.md:5",
            "notes projects/pricing.md:13",
            "notes projects/pricing.md:14",
        ]
    );
    assert_eq!(
        skipped(&out),
        [pair("code", "since"), pair("code", "until")]
    );
    // One entry per argument and repository, since before until. In web no commit is
    // older than the lower bound, which leaves the range open there.
    assert_eq!(
        resolved(&out),
        [
            entry("2026-07-01", "date", PAYMENTS, &p1),
            entry("2026-09-30", "date", PAYMENTS, &p2),
            entry("2026-09-30", "date", WEB, &f.w),
        ]
    );
    // Both bounds include the named day.
    let out = checked(
        &mut ctx,
        json!({"query": "price", "scope": ["commits"], "since": "2026-08-15", "until": "2026-08-15"}),
    );
    assert_eq!(f.set(&out), ["commits payments@p2"]);
    let out = checked(
        &mut ctx,
        json!({"query": "price", "scope": ["notes"], "since": "2026-10-05", "until": "2026-10-05T08:00:00Z"}),
    );
    assert_eq!(f.set(&out), ["notes projects/pricing.md:15"]);
    assert!(
        out.get("resolved").is_none(),
        "a note has no commit to resolve to"
    );

    // An upper bound older than every commit of a repository leaves nothing there.
    let out = checked(
        &mut ctx,
        json!({"query": "price", "scope": ["commits", "diffs"], "until": "2026-06-30"}),
    );
    assert_eq!(f.set(&out), ["commits payments@p1", "diffs payments@p1"]);
    assert_eq!(resolved(&out), [entry("2026-06-30", "date", PAYMENTS, &p1)]);
    let out = checked(
        &mut ctx,
        json!({"query": "price", "scope": ["commits", "diffs"], "until": "2020-01-01"}),
    );
    assert!(hits(&out).is_empty() && resolved(&out).is_empty());

    // A commit and a ref: they belong to one repository, and say nothing about notes.
    let out = checked(
        &mut ctx,
        json!({"query": "price", "scope": ALL_SCOPES, "since": p1.to_hex(), "until": "main"}),
    );
    assert_eq!(f.set(&out), ["commits payments@p2"]);
    assert_eq!(
        skipped(&out),
        [
            pair("code", "since"),
            pair("code", "until"),
            pair("notes", "since"),
            pair("notes", "until")
        ]
    );
    assert_eq!(
        resolved(&out),
        [
            entry(&p1.to_hex(), "commit", PAYMENTS, &p1),
            entry("main", "ref", PAYMENTS, &p3),
            entry("main", "ref", WEB, &f.w),
        ]
    );
    let short = &p2.to_hex()[..9];
    let out = checked(
        &mut ctx,
        json!({"query": "price", "scope": ["commits"], "until": short}),
    );
    assert_eq!(f.set(&out), ["commits payments@p1", "commits payments@p2"]);
    assert_eq!(resolved(&out), [entry(short, "commit", PAYMENTS, &p2)]);
    let out = checked(
        &mut ctx,
        json!({"query": "price", "scope": ["commits"], "until": "release"}),
    );
    assert_eq!(f.set(&out), ["commits payments@p1"]);
    assert_eq!(
        resolved(&out),
        [(
            "release".to_string(),
            "ref".to_string(),
            format!("{PAYMENTS} refs/heads/release"),
            p1.to_hex()
        )]
    );

    // A commit or a ref that no selected repository has is a mistake, not an empty list.
    for key in ["since", "until"] {
        let mut args = json!({"query": "price", "scope": ["commits"]});
        args[key] = json!("0123456789abcdef");
        let err = search_err(&mut ctx, args);
        assert_eq!(err.code(), "not_found", "{key}");
        assert!(err.to_string().contains(key), "{err}");
    }
    let err = search_err(
        &mut ctx,
        json!({"query": "price", "scope": ["commits"], "since": p1.to_hex(), "repo": [WEB]}),
    );
    assert_eq!(err.code(), "not_found");
    // Where no scope uses the argument, nothing is looked up.
    let out = checked(
        &mut ctx,
        json!({"query": "price", "scope": ["code"], "since": "no-such-ref"}),
    );
    assert!(hits(&out).is_empty());
    assert_eq!(skipped(&out), [pair("code", "since")]);
}

#[test]
fn as_of() {
    let (f, mut ctx) = synced();
    let [p1, p2, _] = f.p;
    // A date: the tree at that commit, and the lines valid on that day. Web has no
    // commit that old, so nothing of it is searched.
    let out = checked(
        &mut ctx,
        json!({"query": "price", "scope": ALL_SCOPES, "as_of": "2026-06-15"}),
    );
    assert_eq!(
        f.set(&out),
        [
            "code payments:README.md:3@p1",
            "code payments:src/price.rs:15@p1",
            "code payments:src/price.rs:1@p1",
            "code payments:src/price.rs:8@p1",
            "code payments:src/price.rs:9@p1",
            "notes projects/pricing.md:14",
        ]
    );
    assert_eq!(
        skipped(&out),
        [pair("commits", "as_of"), pair("diffs", "as_of")]
    );
    assert_eq!(resolved(&out), [entry("2026-06-15", "date", PAYMENTS, &p1)]);
    // The first commit is still the head of a tracked ref, so its edges are known.
    assert_eq!(hits(&out)[1]["loc"]["symbol"], "PricingClient.price");

    // A time: the commit not later than it, and for notes the day it falls on.
    let out = checked(
        &mut ctx,
        json!({"query": "price", "as_of": "2026-09-01T00:00:00Z"}),
    );
    assert_eq!(
        resolved(&out),
        [
            entry("2026-09-01T00:00:00Z", "date", PAYMENTS, &p2),
            entry("2026-09-01T00:00:00Z", "date", WEB, &f.w),
        ]
    );
    let labels = f.set(&out);
    assert!(
        labels.contains(&"code payments:src/price.rs:19@p2".to_string()),
        "{labels:?}"
    );
    assert!(labels.contains(&"code web:src/quote.ts:5@w".to_string()));
    assert_eq!(
        labels
            .iter()
            .filter(|l| l.starts_with("notes"))
            .collect::<Vec<_>>(),
        ["notes projects/pricing.md:13"],
        "the decision is valid from that day; the fact of October is not yet"
    );
    // A tree that is not at an indexed head is searched from git, with its symbols.
    let detailed = checked(
        &mut ctx,
        json!({"query": "price", "scope": ["code"], "as_of": "2026-09-01", "repo": [PAYMENTS],
               "verbosity": "detailed"}),
    );
    let top = &hits(&detailed)[0];
    assert_eq!(top["loc"]["commit"], p2.to_hex());
    assert_eq!(top["loc"]["symbol"], "PricingClient.price");
    assert_eq!(top["signature"], "pub fn price(&self) -> u32");
    assert_eq!(top["text"], json!(["    pub fn price(&self) -> u32 {"]));
    assert!(
        top.get("refs").is_none(),
        "edges exist for indexed heads only"
    );

    // A commit or a ref belongs to one repository and says nothing about notes.
    let short = &p1.to_hex()[..8];
    let out = checked(&mut ctx, json!({"query": "price", "as_of": short}));
    assert_eq!(skipped(&out), [pair("notes", "as_of")]);
    assert_eq!(resolved(&out), [entry(short, "commit", PAYMENTS, &p1)]);
    assert_eq!(hits(&out).len(), 5);
    assert!(f.labels(&out).iter().all(|l| l.ends_with("@p1")));
    let out = checked(
        &mut ctx,
        json!({"query": "price", "scope": ["code"], "as_of": "release"}),
    );
    assert_eq!(hits(&out).len(), 5);
    assert_eq!(resolved(&out)[0].1, "ref");
    let err = search_err(
        &mut ctx,
        json!({"query": "price", "as_of": "0123456789abcdef"}),
    );
    assert_eq!(err.code(), "not_found");
    assert!(err.to_string().contains("as_of"), "{err}");
    // A date before everything is an empty answer, not an error.
    let out = checked(&mut ctx, json!({"query": "price", "as_of": "2020-01-01"}));
    assert!(hits(&out).is_empty() && resolved(&out).is_empty());
}

/// A commit the mirror has and no tracked ref reaches: code can be searched at it,
/// a commit range cannot be read from it.
#[test]
fn a_commit_no_tracked_ref_reaches() {
    let (mut f, mut ctx) = synced();
    f.payments
        .write("src/tariff.rs", "pub fn tariff() -> u32 { 7 }\n");
    let orphan = f.payments.commit("Add a tariff");
    sync(&f.t);
    let out = checked(&mut ctx, json!({"query": "tariff", "scope": ["code"]}));
    assert_eq!(hits(&out).len(), 1);
    // The branch is rewound; the commit stays in the mirror.
    f.payments.git(&["reset", "--quiet", "--hard", "HEAD~1"]);
    sync(&f.t);
    let out = checked(&mut ctx, json!({"query": "tariff", "scope": ["code"]}));
    assert!(hits(&out).is_empty());

    // GC-6: the mirror still holds it, but no tracked ref reaches it any more, so it is
    // not served (and never under the name of the tracked ref).
    let err = search_err(
        &mut ctx,
        json!({"query": "tariff", "scope": ["code"], "as_of": orphan.to_hex(), "verbosity": "detailed"}),
    );
    assert_eq!(err.code(), "not_found", "{err}");

    for key in ["since", "until"] {
        let mut args = json!({"query": "tariff", "scope": ["commits"]});
        args[key] = json!(orphan.to_hex());
        let err = search_err(&mut ctx, args);
        assert_eq!(err.code(), "not_found", "{key}: {err}");
    }
}

// ---------------------------------------------------------------------------
// group_by
// ---------------------------------------------------------------------------

fn group(key: &str, count: u64) -> (String, u64) {
    (key.to_string(), count)
}

#[test]
fn group_by_replaces_hits_with_counts() {
    let (f, mut ctx) = synced();
    let by = |ctx: &mut Ctx, group_by: &str, scope: Value| {
        checked(
            ctx,
            json!({"query": "price", "scope": scope, "group_by": group_by}),
        )
    };
    let all = json!(ALL_SCOPES);

    let out = by(&mut ctx, "repo", all.clone());
    assert_eq!(groups(&out), [group(PAYMENTS, 8), group(WEB, 5)]);
    assert_eq!(skipped(&out), [pair("notes", "group_by")]);

    // The path a `path` filter would be compared with; a commit counts once for each
    // path it changed. A note's key carries its vault, `<vault>:<path>` (contract 7.6):
    // the same path in two vaults is two notes.
    let out = by(&mut ctx, "path", all.clone());
    assert_eq!(
        groups(&out),
        [
            group("src/price.rs", 7),
            group("src/quote.ts", 5),
            group("README.md", 3),
            group("person/alex:projects/pricing.md", 3),
            group("person/alex:projects/claims.md", 1),
            group("person/alex:sources/reviews/pricing-review.md", 1),
        ]
    );
    assert!(out.get("skipped").is_none());
    let out = checked(
        &mut ctx,
        json!({"query": "price", "scope": ["commits", "diffs"], "group_by": "path", "path": "**/*.rs"}),
    );
    assert_eq!(groups(&out), [group("src/price.rs", 3)]);

    let out = by(&mut ctx, "lang", all.clone());
    assert_eq!(
        groups(&out),
        [group("rust", 4), group("typescript", 3), group("", 1)]
    );
    assert_eq!(
        skipped(&out),
        [
            pair("notes", "group_by"),
            pair("commits", "group_by"),
            pair("diffs", "group_by")
        ]
    );

    // A line that defines nothing and a line of a source have no kind.
    let out = by(&mut ctx, "kind", all.clone());
    assert_eq!(
        groups(&out),
        [
            group("", 6),
            group("fact", 2),
            group("const", 1),
            group("decision", 1),
            group("function", 1),
            group("method", 1),
            group("status", 1),
        ]
    );
    assert_eq!(
        skipped(&out),
        [pair("commits", "group_by"), pair("diffs", "group_by")]
    );

    let out = by(&mut ctx, "author", all.clone());
    assert_eq!(
        groups(&out),
        [
            group(&format!("{AUTHOR_NAME} <{AUTHOR_EMAIL}>"), 4),
            group("alex@2911fed2", 2),
            group(&format!("claude-code@{}", f.author), 2),
            group("", 1),
            group("Grace Fixture <grace@example.test>", 1),
        ]
    );
    assert_eq!(skipped(&out), [pair("code", "group_by")]);
    // A commit group's key goes back in as `author.person`.
    let out = checked(
        &mut ctx,
        json!({"query": "price", "scope": ["commits"], "author": {"person": "Grace Fixture <grace@example.test>"}}),
    );
    assert_eq!(f.set(&out), ["commits payments@p2"]);

    // Groups count every hit under the filters, and are paged like hits.
    let out = checked(
        &mut ctx,
        json!({"query": "price", "scope": ["code"], "group_by": "path", "repo": [PAYMENTS], "limit": 1}),
    );
    assert_eq!(groups(&out), [group("src/price.rs", 4)]);
    assert_eq!(out["more"], true);
    let next = checked(
        &mut ctx,
        json!({"query": "price", "scope": ["code"], "group_by": "path", "repo": [PAYMENTS], "limit": 5,
               "cursor": out["cursor"]}),
    );
    assert_eq!(groups(&next), [group("README.md", 1)]);
    assert_eq!(next["more"], false);
    let out = by(&mut ctx, "repo", json!(["notes"]));
    assert!(groups(&out).is_empty());
    assert_eq!(skipped(&out), [pair("notes", "group_by")]);
}

// ---------------------------------------------------------------------------
// Paging
// ---------------------------------------------------------------------------

#[test]
fn pages_run_to_the_end_across_scopes_and_repositories() {
    let (mut f, mut ctx) = synced();
    for verbosity in ["concise", "detailed"] {
        let args = json!({"query": "price", "scope": ALL_SCOPES, "verbosity": verbosity});
        let mut whole = args.clone();
        whole["limit"] = json!(200);
        let whole = checked(&mut ctx, whole);
        assert_eq!(hits(&whole).len(), 18);
        for limit in [1, 4, 7, 18, 19] {
            let mut pages: Vec<Value> = Vec::new();
            let mut cursor: Option<Value> = None;
            let mut calls = 0;
            loop {
                let mut page = args.clone();
                page["limit"] = json!(limit);
                if let Some(cursor) = cursor.take() {
                    page["cursor"] = cursor;
                }
                let out = checked(&mut ctx, page);
                calls += 1;
                assert!(hits(&out).len() <= limit);
                pages.extend(hits(&out).iter().cloned());
                if out["more"] == false {
                    break;
                }
                assert_eq!(hits(&out).len(), limit, "a page that is followed is full");
                cursor = Some(out["cursor"].clone());
            }
            assert_eq!(&pages, hits(&whole), "limit {limit}");
            assert_eq!(calls, 18usize.div_ceil(limit), "limit {limit}");
        }
    }
    // The default limit is 20.
    let out = checked(&mut ctx, json!({"query": "e", "scope": ALL_SCOPES}));
    assert_eq!(hits(&out).len(), 20);
    assert_eq!(out["more"], true);

    // A cursor continues the call that returned it: `limit` and `verbosity` may
    // change between pages, nothing else.
    let args = json!({"query": "price", "scope": ALL_SCOPES, "limit": 5});
    let first = checked(&mut ctx, args.clone());
    let cursor = first["cursor"].clone();
    let second = checked(
        &mut ctx,
        json!({"query": "price", "scope": ALL_SCOPES, "limit": 2, "verbosity": "detailed", "cursor": cursor}),
    );
    assert_eq!(hits(&second).len(), 2);
    assert!(hits(&second)[0].get("text").is_some());
    let err = search_err(
        &mut ctx,
        json!({"query": "prices", "scope": ALL_SCOPES, "limit": 5, "cursor": cursor}),
    );
    assert_eq!(field_of(&err), "cursor");
    let err = search_err(
        &mut ctx,
        json!({"query": "price", "scope": ["code"], "limit": 5, "cursor": cursor}),
    );
    assert_eq!(field_of(&err), "cursor");
    let err = search_err(
        &mut ctx,
        json!({"query": "price", "cursor": "not-a-cursor"}),
    );
    assert_eq!(field_of(&err), "cursor");

    // A cursor of a search that reads no repository does not care about heads.
    let notes = json!({"query": "price", "scope": ["notes"], "limit": 2});
    let notes_first = checked(&mut ctx, notes.clone());
    let notes_cursor = notes_first["cursor"].clone();

    // A head moves: the cursor of a search over that repository expires.
    f.payments.write("src/price.rs", PRICE_RS_V1);
    f.payments.commit("Stop rounding the price");
    sync(&f.t);
    let mut again = args.clone();
    again["cursor"] = cursor;
    let err = search_err(&mut ctx, again);
    assert_eq!(err.code(), "cursor_expired");
    let mut notes_again = notes.clone();
    notes_again["cursor"] = notes_cursor;
    let out = checked(&mut ctx, notes_again);
    assert_eq!(hits(&out).len(), 2);
    // Made again without a cursor, the call answers at the new head.
    let out = checked(&mut ctx, args);
    assert!(
        hits(&out)
            .iter()
            .all(|h| h["loc"]["commit"] != f.p[2].to_hex())
    );
}

/// A session keeps at most `MAX_OPEN` repositories open, so a search over more than
/// that reads the code hits of its page from views it has to open again.
#[test]
fn more_repositories_than_a_session_keeps_open() {
    let tmp = tempfile::tempdir().unwrap();
    let mut repo = TestRepo::init(tmp.path().join("upstream"));
    repo.write("a.rs", "fn price() -> u32 { 1 }\n");
    let head = repo.commit("Add the price");
    let count = exograph::mcp::views::MAX_OPEN + 2;
    let ids: Vec<String> = (0..count)
        .map(|i| format!("example.test/many/r{i:02}"))
        .collect();
    let pairs: Vec<(&str, &TestRepo)> = ids.iter().map(|id| (id.as_str(), &repo)).collect();
    let t = TestRoot::new(tmp.path().join("root"), &pairs);
    sync(&t);
    let mut ctx = code_session(&t);

    let args = json!({"query": "price", "scope": ["code", "commits"], "verbosity": "detailed"});
    let mut whole = args.clone();
    whole["limit"] = json!(200);
    let whole = checked(&mut ctx, whole);
    assert_eq!(hits(&whole).len(), 2 * count);
    for (scope, text) in [
        ("code", "fn price() -> u32 { 1 }"),
        ("commits", "Add the price"),
    ] {
        let of_scope: Vec<&Value> = hits(&whole)
            .iter()
            .filter(|h| h["scope"] == scope)
            .collect();
        // Every repository, in repository order, each with the same score.
        let repos: Vec<&str> = of_scope
            .iter()
            .map(|h| h["loc"]["repo"].as_str().unwrap())
            .collect();
        assert_eq!(
            repos,
            ids.iter().map(String::as_str).collect::<Vec<_>>(),
            "{scope}"
        );
        for hit in of_scope {
            assert_eq!(hit["score"], 1.0);
            assert_eq!(hit["text"], json!([text]));
            assert_eq!(hit["loc"]["commit"], head.to_hex());
        }
    }
    assert!(ctx.views.open_repos() <= exograph::mcp::views::MAX_OPEN);

    let mut pages: Vec<Value> = Vec::new();
    let mut page = args.clone();
    page["limit"] = json!(25);
    loop {
        let out = checked(&mut ctx, page.clone());
        pages.extend(hits(&out).iter().cloned());
        if out["more"] == false {
            break;
        }
        page["cursor"] = out["cursor"].clone();
    }
    assert_eq!(&pages, hits(&whole));

    let out = checked(
        &mut ctx,
        json!({"query": "price", "scope": ["code", "commits"], "group_by": "repo", "limit": 200}),
    );
    assert_eq!(groups(&out).len(), count);
    assert!(groups(&out).iter().all(|(_, n)| *n == 2));
    let out = checked(
        &mut ctx,
        json!({"query": "price", "scope": ["code", "commits"], "group_by": "path"}),
    );
    assert_eq!(groups(&out), [group("a.rs", 2 * count as u64)]);
}

// ---------------------------------------------------------------------------
// Errors, the state before the first sync, rebuilds and the read-set
// ---------------------------------------------------------------------------

#[test]
fn before_anything_is_indexed() {
    let f = fixture();
    let mut ctx = session(&f.t);
    // The default call covers what there is. That is nothing yet, and "no hits" would
    // be a claim about repositories nobody searched: the call says it cannot answer.
    for args in [
        json!({"query": "price"}),
        json!({"query": "price", "repo": ["example.test/acme/*"]}),
        json!({"query": "price", "scope": ["code"], "group_by": "path"}),
        json!({"query": "price", "scope": ["commits"]}),
    ] {
        let err = search_err(&mut ctx, args.clone());
        assert_eq!(err.code(), "not_indexed", "{args}: {err}");
        assert!(err.to_string().contains(PAYMENTS), "{args}: {err}");
    }
    let err = search_err(&mut ctx, json!({"query": "price"}));
    assert!(
        err.to_string().contains("the vault is not indexed yet"),
        "{err}"
    );
    // What the caller names must be answerable.
    let err = search_err(&mut ctx, json!({"query": "price", "repo": [PAYMENTS]}));
    assert_eq!(err.code(), "not_indexed");
    let err = search_err(&mut ctx, json!({"query": "price", "scope": ["notes"]}));
    assert_eq!(err.code(), "not_indexed");
    // A failed call serves nothing.
    assert!(ctx.read_set.code.is_empty() && ctx.read_set.notes.is_empty());

    sync(&f.t);
    let out = checked(&mut ctx, json!({"query": "price", "scope": ["notes"]}));
    assert_eq!(hits(&out).len(), 5, "the session follows the index");
}

/// One repository is indexed and the other is not, as during a first sync. Found on a
/// real root: `search` answered `{"hits": [], "more": false}` for a name that the
/// repository still being indexed defines.
#[test]
fn nothing_found_while_a_repository_is_unindexed_is_not_an_empty_answer() {
    let f = fixture();
    let lease = wait_for_lease(&f.t.root);
    let options = SyncOptions {
        fetch: true,
        repo: Some(PAYMENTS.to_string()),
    };
    assert!(sync_all(&f.t.root, &lease, &options).unwrap().ok());
    drop(lease);
    let mut ctx = code_session(&f.t);

    // What the indexed repository holds is served, from it alone.
    let out = checked(
        &mut ctx,
        json!({"query": "round_to_cents", "scope": ["code"]}),
    );
    assert!(!hits(&out).is_empty());
    assert!(hits(&out).iter().all(|h| h["loc"]["repo"] == PAYMENTS));
    // `PRICE_LABEL` is only in the repository that is not indexed yet.
    for args in [
        json!({"query": "PRICE_LABEL", "scope": ["code"]}),
        json!({"query": "PRICE_LABEL", "mode": "literal", "scope": ["code"], "group_by": "repo"}),
        json!({"query": "PRICE_LABEL", "scope": ["code"], "repo": ["example.test/acme/*"]}),
    ] {
        let err = search_err(&mut ctx, args.clone());
        assert_eq!(err.code(), "not_indexed", "{args}: {err}");
        assert!(err.to_string().contains(WEB), "{args}: {err}");
        assert!(!err.to_string().contains(PAYMENTS), "{args}: {err}");
    }
    // Asked of the indexed repository alone, "no hits" is the answer.
    let out = checked(
        &mut ctx,
        json!({"query": "PRICE_LABEL", "scope": ["code"], "repo": [PAYMENTS]}),
    );
    assert!(hits(&out).is_empty());

    // Once everything is indexed the same call finds it.
    sync(&f.t);
    let out = checked(&mut ctx, json!({"query": "PRICE_LABEL", "scope": ["code"]}));
    assert!(hits(&out).iter().any(|h| h["loc"]["repo"] == WEB));
}

/// `Hit.text` is "the matching lines, verbatim" (contract 3.2): every one of them.
#[test]
fn a_commit_or_diff_hit_carries_every_matching_line() {
    let tmp = tempfile::tempdir().unwrap();
    let mut repo = TestRepo::init(tmp.path().join("upstream"));
    let content: String = (0..30).map(|i| format!("needle {i}\n")).collect();
    repo.write("many.txt", content);
    let body: String = (0..25)
        .map(|i| format!("needle in the body, line {i}\n"))
        .collect();
    repo.commit(&format!("Add a needle\n\n{body}"));
    let t = TestRoot::new(tmp.path().join("root"), &[(PAYMENTS, &repo)]);
    sync(&t);
    let mut ctx = code_session(&t);

    let out = checked(
        &mut ctx,
        json!({"query": "needle", "mode": "literal", "scope": ["diffs"], "verbosity": "detailed"}),
    );
    let text = hits(&out)[0]["text"].as_array().unwrap();
    assert_eq!(text.len(), 30, "{text:?}");
    assert_eq!(text[0], "+needle 0");
    assert_eq!(text[29], "+needle 29");

    let out = checked(
        &mut ctx,
        json!({"query": "needle", "mode": "literal", "scope": ["commits"], "verbosity": "detailed"}),
    );
    let text = hits(&out)[0]["text"].as_array().unwrap();
    assert_eq!(text.len(), 26, "{text:?}");
    assert_eq!(text[0], "Add a needle");
    assert_eq!(text[25], "needle in the body, line 24");
}

/// A repository whose commits or diffs hold no match is not a group, and so a search
/// that found nothing still says when a selected repository has no index.
#[test]
fn a_repository_without_a_matching_commit_is_not_a_group() {
    let (_f, mut ctx) = synced();
    for scope in ["commits", "diffs"] {
        let out = checked(
            &mut ctx,
            json!({"query": "zzzzqqqq", "scope": [scope], "group_by": "repo"}),
        );
        assert_eq!(groups(&out), [], "{scope}");
        let out = checked(
            &mut ctx,
            json!({"query": "rounding", "scope": [scope], "group_by": "repo"}),
        );
        assert_eq!(groups(&out), [group(PAYMENTS, 1)], "{scope}");
    }

    let f = fixture();
    let lease = wait_for_lease(&f.t.root);
    let options = SyncOptions {
        fetch: true,
        repo: Some(PAYMENTS.to_string()),
    };
    assert!(sync_all(&f.t.root, &lease, &options).unwrap().ok());
    drop(lease);
    let mut ctx = code_session(&f.t);
    for scope in ["commits", "diffs"] {
        let args = json!({"query": "zzzzqqqq", "scope": [scope], "group_by": "repo"});
        let err = search_err(&mut ctx, args);
        assert_eq!(err.code(), "not_indexed", "{scope}: {err}");
        assert!(err.to_string().contains(WEB), "{scope}: {err}");
    }
}

/// The history module stops a scan of diffs after a fixed amount of work. The hits it
/// found are served, and `partial` names the repository and the commit it stopped in,
/// so that the answer never looks complete when it is not (rule 5, decision D2).
#[test]
fn a_scan_that_reaches_its_cap_is_a_partial_answer() {
    let tmp = tempfile::tempdir().unwrap();
    let mut repo = TestRepo::init(tmp.path().join("upstream"));
    repo.write("first.txt", "needle\n");
    repo.commit("Add the first needle");
    for i in 0..=exograph::history::SCAN_MAX_CHANGES {
        repo.write(&format!("many/f{i:05}.txt"), format!("needle {i}\n"));
    }
    let big = repo.commit("Add many needles");
    repo.write("last.txt", "needle\n");
    let last = repo.commit("Add the last needle");
    let t = TestRoot::new(tmp.path().join("root"), &[(PAYMENTS, &repo)]);
    sync(&t);
    let mut ctx = code_session(&t);

    let out = checked(&mut ctx, json!({"query": "needle", "scope": ["diffs"]}));
    // The scan read the newest commit and stopped inside the big one.
    let stopped = big.to_hex();
    assert_eq!(
        out["partial"],
        json!([{"repo": PAYMENTS, "stopped_at": stopped}]),
        "{out}"
    );
    assert_eq!(hits(&out).len(), 1, "{out}");
    assert_eq!(hits(&out)[0]["loc"]["commit"], last.to_hex());
    assert_eq!(ctx.read_set.tools.get("search"), Some(&1), "it was served");
    // Grouped, the same.
    let out = checked(
        &mut ctx,
        json!({"query": "needle", "scope": ["diffs"], "group_by": "repo"}),
    );
    assert_eq!(out["partial"][0]["stopped_at"], stopped);
    assert_eq!(groups(&out), [group(PAYMENTS, 1)]);
    // The two calls the field points to cover the rest of the range: up to that
    // commit, with a path narrow enough for the limit.
    let up_to = checked(
        &mut ctx,
        json!({"query": "needle", "scope": ["diffs"], "repo": [PAYMENTS], "until": stopped,
               "path": "first.txt"}),
    );
    assert_eq!(hits(&up_to).len(), 1);
    assert!(up_to.get("partial").is_none());
    // Narrowed, the same search is whole; and the other scopes never read diffs.
    let out = checked(
        &mut ctx,
        json!({"query": "needle", "scope": ["diffs"], "path": "first.txt"}),
    );
    assert_eq!(hits(&out).len(), 1);
    assert!(out.get("partial").is_none());
    let out = checked(
        &mut ctx,
        json!({"query": "needle", "scope": ["commits"], "mode": "literal"}),
    );
    assert_eq!(hits(&out).len(), 3);
    let out = checked(
        &mut ctx,
        json!({"query": "needle", "scope": ["code"], "group_by": "repo"}),
    );
    assert_eq!(
        groups(&out),
        [group(
            PAYMENTS,
            exograph::history::SCAN_MAX_CHANGES as u64 + 3
        )]
    );
}

/// Some repositories are indexed and one is not: the hits from the indexed ones are
/// served, and `unindexed` says which one was left out (decision D2).
#[test]
fn hits_from_the_indexed_part_name_what_is_not_indexed() {
    let f = fixture();
    let lease = wait_for_lease(&f.t.root);
    let options = SyncOptions {
        fetch: true,
        repo: Some(PAYMENTS.to_string()),
    };
    assert!(sync_all(&f.t.root, &lease, &options).unwrap().ok());
    drop(lease);
    let mut ctx = code_session(&f.t);
    for args in [
        json!({"query": "price", "scope": ["code"]}),
        json!({"query": "price", "scope": ["code"], "group_by": "repo"}),
        json!({"query": "price", "scope": ["code"], "repo": ["example.test/acme/*"]}),
    ] {
        let out = checked(&mut ctx, args.clone());
        assert_eq!(out["unindexed"], json!({"repos": [WEB]}), "{args}: {out}");
    }
    // Asked of the indexed repository alone, nothing was left out.
    let out = checked(
        &mut ctx,
        json!({"query": "price", "scope": ["code"], "repo": [PAYMENTS]}),
    );
    assert!(out.get("unindexed").is_none());
    sync(&f.t);
    let out = checked(&mut ctx, json!({"query": "price", "scope": ["code"]}));
    assert!(out.get("unindexed").is_none());
}

/// A `words` query that no hit holds whole gets the notes lines that hold the most of
/// its words, marked `match: "partial"`, instead of an empty list that sends the
/// caller into rounds of retries (token profile, cut 3; eval question g096).
#[test]
fn no_hit_with_every_word_gives_the_best_partial_matches_marked() {
    let (f, mut ctx) = synced();
    // "dollars" and "weekly" are nowhere; the fact line holds "price" and "kept".
    for args in [
        json!({"query": "price kept dollars weekly"}),
        json!({"query": "price kept dollars weekly", "scope": ["notes"], "verbosity": "detailed"}),
    ] {
        let out = checked(&mut ctx, args.clone());
        assert_eq!(out["match"], "partial", "{args}: {out}");
        assert_eq!(out["words"], 4);
        assert_eq!(f.labels(&out), ["notes projects/pricing.md:15"], "{args}");
        assert_eq!(hits(&out)[0]["matched"], 2);
        assert_eq!(hits(&out)[0]["score"], 1.0);
    }
    // More words held ranks first, whatever the full-text rank.
    let out = checked(
        &mut ctx,
        json!({"query": "the price came legacy cache kept cents zzz", "scope": ["notes"]}),
    );
    assert_eq!(out["match"], "partial");
    assert_eq!(
        f.labels(&out),
        [
            "notes projects/pricing.md:14",
            "notes projects/pricing.md:15"
        ],
        "{out}"
    );
    assert_eq!(
        hits(&out)
            .iter()
            .map(|h| h["matched"].as_u64().unwrap())
            .collect::<Vec<_>>(),
        [5, 4]
    );
    assert!(hits(&out)[0]["score"].as_f64() > hits(&out)[1]["score"].as_f64());
    // A line that holds fewer than half the words is no partial match.
    let out = checked(
        &mut ctx,
        json!({"query": "price aaa bbb ccc", "scope": ["notes"]}),
    );
    assert_eq!(hits(&out).len(), 0);
    assert!(out.get("match").is_none() && out.get("words").is_none());
    // A full match is never marked, and other modes and one-word queries never fall
    // back.
    let out = checked(&mut ctx, json!({"query": "price kept"}));
    assert!(out.get("match").is_none() && hits(&out)[0].get("matched").is_none());
    for args in [
        json!({"query": "price kept dollars", "mode": "literal"}),
        json!({"query": "dollars"}),
        json!({"query": "price kept dollars weekly", "scope": ["code"]}),
        json!({"query": "price kept dollars weekly", "scope": ["notes"], "group_by": "kind"}),
    ] {
        let out = checked(&mut ctx, args.clone());
        assert!(out.get("match").is_none(), "{args}: {out}");
        assert!(out["hits"].as_array().is_none_or(Vec::is_empty), "{args}");
    }
}

/// Every answer is bounded in bytes, not lines (decision D2, AWAY-REPORT 4B-1): a
/// one-line bundle of over a megabyte comes back shortened, and the object that held it
/// says `cut: true`.
#[test]
fn an_answer_is_bounded_in_bytes_and_says_what_it_cut() {
    let tmp = tempfile::tempdir().unwrap();
    let mut repo = TestRepo::init(tmp.path().join("upstream"));
    let bundle = "var a=1;".repeat(150_000);
    repo.write("dist/app.min.js", format!("{bundle}\n"));
    repo.write("src/small.js", "var small = 1;\n");
    repo.commit("Add a bundle");
    let t = TestRoot::new(tmp.path().join("root"), &[(PAYMENTS, &repo)]);
    sync(&t);
    let mut ctx = code_session(&t);
    let cap = exograph::mcp::support::ANSWER_MAX_BYTES;
    let size = |v: &Value| serde_json::to_vec(v).unwrap().len();

    let out = checked(
        &mut ctx,
        json!({"query": "var", "scope": ["code"], "verbosity": "detailed"}),
    );
    assert!(size(&out) <= cap, "{}", size(&out));
    let big = hits(&out)
        .iter()
        .find(|h| h["loc"]["path"] == "dist/app.min.js")
        .unwrap();
    assert_eq!(big["cut"], true);
    assert!(big["text"][0].as_str().unwrap().starts_with("var a=1;"));
    let small = hits(&out)
        .iter()
        .find(|h| h["loc"]["path"] == "src/small.js")
        .unwrap();
    assert!(small.get("cut").is_none());
    assert_eq!(small["text"][0], "var small = 1;");

    let read = call_tool(
        &mut ctx,
        "read",
        &json!({"repo": PAYMENTS, "path": "dist/app.min.js"}),
    )
    .unwrap();
    assert!(size(&read) <= cap, "{}", size(&read));
    assert_eq!(read["cut"], true);
    let typed: exograph::mcp::types::ReadResult = serde_json::from_value(read.clone()).unwrap();
    assert_eq!(serde_json::to_value(&typed).unwrap(), read);
    // A small answer is whole and says nothing.
    let read = call_tool(
        &mut ctx,
        "read",
        &json!({"repo": PAYMENTS, "path": "src/small.js"}),
    )
    .unwrap();
    assert!(read.get("cut").is_none());
}

#[test]
fn arguments_the_schema_refuses() {
    let (_f, mut ctx) = synced();
    for (args, field) in [
        (json!({}), "query"),
        (json!({"query": ""}), "query"),
        (json!({"query": "   "}), "query"),
        (json!({"query": "x", "mode": "fuzzy"}), "mode"),
        (json!({"query": "x", "scope": []}), "scope"),
        (json!({"query": "x", "scope": ["issues"]}), "scope[0]"),
        (json!({"query": "x", "group_by": "month"}), "group_by"),
        (json!({"query": "x", "limit": 0}), "limit"),
        (json!({"query": "x", "limit": 201}), "limit"),
        (json!({"query": "x", "author": {}}), "author"),
        (json!({"query": "x", "verbosity": "full"}), "verbosity"),
        (json!({"query": "x", "op": "log"}), "op"),
        (json!({"query": "[a-", "mode": "regex"}), "query"),
    ] {
        let err = search_err(&mut ctx, args.clone());
        assert_eq!(field_of(&err), field, "{args}");
    }
    assert!(
        ctx.read_set.tools.is_empty(),
        "a refused call is not counted"
    );
}

/// The calls whose answers must not depend on how the index came to be.
fn standing_calls() -> Vec<Value> {
    vec![
        json!({"query": "price"}),
        json!({"query": "price", "scope": ALL_SCOPES, "verbosity": "detailed"}),
        json!({"query": "price client", "scope": ALL_SCOPES, "limit": 3}),
        json!({"query": "pricing client", "mode": "literal", "scope": ALL_SCOPES, "verbosity": "detailed"}),
        json!({"query": "\\bround", "mode": "regex", "scope": ALL_SCOPES}),
        json!({"query": "price", "scope": ALL_SCOPES, "since": "2026-07-01", "until": "2026-09-30"}),
        json!({"query": "price", "as_of": "2026-09-01", "verbosity": "detailed"}),
        json!({"query": "price", "scope": ALL_SCOPES, "ref": "release"}),
        json!({"query": "price", "scope": ALL_SCOPES, "group_by": "path"}),
        json!({"query": "price", "scope": ALL_SCOPES, "group_by": "author"}),
        json!({"query": "price", "scope": ALL_SCOPES, "group_by": "kind"}),
    ]
}

fn standing_answers(ctx: &mut Ctx) -> Vec<String> {
    standing_calls()
        .into_iter()
        .map(|args| {
            let out = checked(ctx, args.clone());
            // Follow one cursor too, so that a cursor's place is part of the answer.
            let mut text = serde_json::to_string(&out).unwrap();
            if out["more"] == true {
                let mut next = args;
                next["cursor"] = out["cursor"].clone();
                text.push_str(&serde_json::to_string(&checked(ctx, next)).unwrap());
            }
            text
        })
        .collect()
}

#[test]
fn answers_are_identical_after_the_index_is_deleted_and_rebuilt() {
    let (f, mut ctx) = synced();
    let before = standing_answers(&mut ctx);
    assert!(before.iter().all(|answer| answer.len() > 40));
    // Notes are among them: a session that read no vault would pass the comparison
    // below with answers about code alone.
    assert!(
        before
            .iter()
            .any(|answer| answer.contains("projects/pricing.md")),
        "the standing answers hold no note"
    );

    std::fs::remove_dir_all(f.t.root.index_dir()).unwrap();
    let err = search_err(&mut ctx, json!({"query": "price", "scope": ["notes"]}));
    assert_eq!(err.code(), "not_indexed");
    sync(&f.t);

    // The same session, and a new one: byte for byte, cursors included.
    assert_eq!(standing_answers(&mut ctx), before);
    let mut fresh = session(&f.t);
    assert_eq!(standing_answers(&mut fresh), before);
    // And no integer id or state value found its way into an answer.
    for answer in &before {
        for word in ["ref_id", "blob_id", "tree_id", "indexed_at", "\"id\":1"] {
            assert!(!answer.contains(word), "{word} in {answer}");
        }
    }
}

#[test]
fn the_read_set_records_every_location_served() {
    let (f, mut ctx) = synced();
    let out = checked(&mut ctx, json!({"query": "price", "scope": ALL_SCOPES}));
    let served = readset::collect(&out);
    let [p1, p2, p3] = f.p;
    // Code at the granularity served: the symbol where a hit names one, else the line.
    assert_eq!(
        served.code.iter().map(String::as_str).collect::<Vec<_>>(),
        [
            format!("code://{PAYMENTS}/README.md#L3@{p3}"),
            format!("code://{PAYMENTS}/src/price.rs#L1@{p3}"),
            format!("code://{PAYMENTS}/src/price.rs#L8@{p3}"),
            format!("code://{PAYMENTS}/src/price.rs#PricingClient.price@{p3}"),
            format!("code://{PAYMENTS}/src/price.rs#quote@{p3}"),
            format!("code://{WEB}/src/quote.ts#PRICE_LABEL@{}", f.w),
            format!("code://{WEB}/src/quote.ts#showQuote@{}", f.w),
        ]
    );
    assert_eq!(
        served
            .commits
            .iter()
            .map(String::as_str)
            .collect::<Vec<_>>(),
        {
            let mut commits = vec![
                format!("code://{PAYMENTS}@{p1}"),
                format!("code://{PAYMENTS}@{p2}"),
                format!("code://{WEB}@{}", f.w),
            ];
            commits.sort();
            commits
        }
    );
    let notes: Vec<&str> = served
        .notes
        .iter()
        .map(|(_, path, _)| path.as_str())
        .collect();
    assert_eq!(
        notes,
        [
            "projects/claims.md",
            "projects/pricing.md",
            "sources/reviews/pricing-review.md"
        ]
    );
    // The session's read-set holds exactly that, and counts the call.
    assert_eq!(ctx.read_set.code.len(), 7);
    assert_eq!(ctx.read_set.commits.len(), 3);
    assert_eq!(ctx.read_set.notes.len(), 3);
    assert!(
        ctx.read_set
            .notes
            .iter()
            .all(|n| n.checksum.starts_with("sha256:"))
    );
    assert_eq!(ctx.read_set.tools.get("search"), Some(&1));

    // A page serves only its own hits; groups serve no location at all.
    let mut other = session(&f.t);
    let page = checked(
        &mut other,
        json!({"query": "price", "scope": ["code"], "limit": 1}),
    );
    assert_eq!(hits(&page).len(), 1);
    assert_eq!(
        other.read_set.code,
        [format!(
            "code://{PAYMENTS}/src/price.rs#PricingClient.price@{p3}"
        )]
    );
    checked(
        &mut other,
        json!({"query": "price", "scope": ALL_SCOPES, "group_by": "path"}),
    );
    assert_eq!(other.read_set.code.len(), 1);
    assert!(other.read_set.notes.is_empty() && other.read_set.commits.is_empty());
    assert_eq!(other.read_set.tools.get("search"), Some(&2));
}
