//! The `map` tool through `mcp::call_tool`, on a root the test builds: four fixture
//! repositories (three under one host, one with an id of a single segment), two tracked
//! refs, a CODEOWNERS file, and a vault whose anchors pin the fixture's own commits.
//!
//! Every answer is also read back into [`MapResult`] and checked against its budget
//! ([`ask`]). What a directory holds is compared with what `git ls-tree` says, not with
//! a list written here.
//!
//! `map` takes no `cursor`: what does not fit `budget_tokens` is cut and flagged, and a
//! caller asks again with a larger budget or for a child node. The paging checks of the
//! other tools therefore have one counterpart here, the budget test, and the counterpart
//! of an expired cursor is the test that a session's next answer follows a push.

use std::collections::BTreeMap;

use exograph::Error;
use exograph::git::testkit::{BASE_TIME, TestRepo};
use exograph::mcp::types::MapResult;
use exograph::mcp::{Ctx, call_tool, readset};
use exograph::store::testkit::{self, CONFIG_HEAD, PRINCIPAL, TestRoot, wait_for_lease};
use exograph::store::{SyncOptions, sync_all};
use exograph::util::{Oid, format_rfc3339, line_id, note_checksum};
use serde_json::{Value, json};

const PAYMENTS: &str = "example.test/acme/payments";
const WEB: &str = "example.test/acme/web";
const TOOL: &str = "example.test/other/tool";
const LOCAL: &str = "local";

const DAY: i64 = 86_400;

/// How many generated files the `tool` repository holds in `gen/`.
const GENERATED: usize = 300;

const MAIN_RS: &str = r#"mod price;

use crate::price::quote;

fn main() {
    println!("{}", quote(3));
}
"#;

const PRICE_RS_V1: &str = r#"/// The price of a number of units, in cents.
pub fn quote(units: u32) -> u32 {
    round(units * 105)
}

fn round(value: u32) -> u32 {
    value
}
"#;

const PRICE_RS_V2: &str = r#"/// The price of a number of units, in cents.
pub fn quote(units: u32) -> u32 {
    round(units * 105)
}

fn round(value: u32) -> u32 {
    (value + 5) / 10 * 10
}
"#;

const APP_PY: &str = r#"from flask import Flask

app = Flask(__name__)


@app.route("/health")
def health():
    return "ok"
"#;

const OPENAPI: &str = r#"openapi: 3.0.3
info:
  title: Payments
  version: 0.3.0
paths:
  /v1/payments:
    post:
      operationId: createPayment
      responses:
        "201":
          description: Created
  /v1/payments/{id}:
    get:
      operationId: getPayment
      responses:
        "200":
          description: Found
"#;

const CODEOWNERS: &str = "\
# Who reviews what
*           @acme/payments
/docs/      @acme/writers grace@example.test
/src/       @acme/core
/svc/*.py   @acme/services
/vendor/
";

const APP_JS: &str = r#"const { render } = require("./quote");

function main() {
  return render("sku-1");
}

module.exports = { main };
"#;

const QUOTE_JS: &str = r#"function render(sku) {
  return "quote for " + sku;
}

module.exports = { render };
"#;

const GO_MAIN: &str = r#"package main

import "fmt"

func main() {
	fmt.Println("tool")
}
"#;

struct Fixture {
    _tmp: tempfile::TempDir,
    payments: TestRepo,
    web: TestRepo,
    tool: TestRepo,
    local: TestRepo,
    t: TestRoot,
}

/// The four upstream repositories.
///
/// `payments` has an old first commit and then, 120 days later, the commits its churn
/// counts; a branch `release` that leaves `main` after the second commit; two authors.
fn origins(dir: &std::path::Path) -> (TestRepo, TestRepo, TestRepo, TestRepo) {
    let mut payments = TestRepo::init(dir.join("payments"));
    payments.write("README.md", "# payments\n\nCharges and refunds.\n");
    payments.write("docs/guide.md", "# Guide\n\nHow to charge a card.\n");
    payments.commit("Start the payments service");
    payments.set_time(BASE_TIME + 120 * DAY);
    payments.write(
        "Cargo.toml",
        "[package]\nname = \"payments\"\nversion = \"0.3.0\"\nedition = \"2021\"\n",
    );
    payments.write("src/main.rs", MAIN_RS);
    payments.write("src/price.rs", PRICE_RS_V1);
    payments.write(".github/CODEOWNERS", CODEOWNERS);
    payments.commit("Add the price function");
    payments.branch("release");
    payments.checkout("release");
    payments.write(
        "hotfix/patch.rs",
        "pub fn patched() -> bool {\n    true\n}\n",
    );
    payments.remove("docs");
    payments.write(".github/CODEOWNERS", "* @acme/release\n");
    payments.commit("Patch the release");
    payments.checkout("main");
    payments.write("svc/app.py", APP_PY);
    payments.write("svc/__main__.py", "from app import app\n\napp.run()\n");
    payments.write("openapi.yaml", OPENAPI);
    payments.commit_as(
        "Add the HTTP service",
        "Grace Fixture",
        "grace@example.test",
    );
    payments.write("docs/api/intro.md", "# API\n\nSee openapi.yaml.\n");
    payments.write(
        "assets/logo.png",
        b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR fixture",
    );
    payments.commit("Describe the API");
    payments.write("src/price.rs", PRICE_RS_V2);
    payments.commit("Round to the nearest ten");

    let mut web = TestRepo::init(dir.join("web"));
    web.write(
        "package.json",
        "{\n  \"name\": \"@acme/web\",\n  \"version\": \"1.0.0\",\n  \"main\": \"src/app.js\"\n}\n",
    );
    web.write("src/app.js", APP_JS);
    web.write("src/quote.js", QUOTE_JS);
    web.commit("Start the web front end");

    let mut tool = TestRepo::init(dir.join("tool"));
    tool.write("go.mod", "module example.test/other/tool\n\ngo 1.22\n");
    tool.write("main.go", GO_MAIN);
    for i in 0..GENERATED {
        tool.write(&format!("gen/table-{i:03}.txt"), format!("row {i}\n"));
    }
    tool.commit("Add the tool and its tables");

    let mut local = TestRepo::init(dir.join("local"));
    local.write("notes.txt", "scratch\n");
    local.commit("Add a scratch file");

    (payments, web, tool, local)
}

/// The vault: three notes whose anchors pin the heads of the fixture repositories.
/// Returns each note's text by path.
fn write_vault(
    t: &TestRoot,
    payments: &Oid,
    web: &Oid,
    tool: &Oid,
    local: &Oid,
) -> BTreeMap<&'static str, String> {
    let by = "#stated (by:alex 2026-12-01)";
    let pricing = format!(
        "# Pricing\n\n## Observations\n\n\
         - [fact] Quotes are computed in code://{PAYMENTS}/src/price.rs#quote@{payments} {by}\n\
         - [fact] The program starts at code://{PAYMENTS}/src/main.rs#L5-L7@{payments} {by}\n\
         - [fact] This line cites no code {by}\n\
         - [fact] The guide code://{PAYMENTS}/docs/guide.md@{payments} names the page code://{WEB}/src/app.js@{web} {by}\n\
         - [note] The service was read as a whole at code://{PAYMENTS}@{payments} (by:alex 2026-12-01)\n\
         - [idea] Claims may reuse it code://example.test/acme/claims/src/intake.rs@0123456789abcdef0123456789abcdef01234567 #hunch (by:alex 2026-12-01)\n"
    );
    let web_note = format!(
        "# Web\n\n## Observations\n\n\
         - [fact] The page is rendered by code://{WEB}/src/app.js#main@{web} {by}\n\
         - [fact] The tables come from code://{TOOL}/main.go@{tool} {by}\n\
         - [fact] Scratch notes live in code://{LOCAL}/notes.txt@{local} {by}\n"
    );
    let mut tables = String::from("# Tables\n\n## Observations\n\n");
    for i in 0..40 {
        tables.push_str(&format!(
            "- [fact] Table {i} is generated code://{TOOL}/gen/table-{i:03}.txt@{tool} {by}\n"
        ));
    }
    let notes = BTreeMap::from([
        ("projects/pricing.md", pricing),
        ("architecture/web.md", web_note),
        ("projects/tables.md", tables),
    ]);
    for (path, text) in &notes {
        t.write_note(path, text);
    }
    notes
}

fn fixture() -> (Fixture, BTreeMap<&'static str, String>) {
    let tmp = tempfile::tempdir().unwrap();
    let (payments, web, tool, local) = origins(&tmp.path().join("upstream"));
    let mut config = String::from(CONFIG_HEAD);
    // Not in id order, and `payments` tracks two refs.
    for (id, repo, refs) in [
        (WEB, &web, r#"["HEAD"]"#),
        (LOCAL, &local, r#"["HEAD"]"#),
        (PAYMENTS, &payments, r#"["HEAD", "release"]"#),
        (TOOL, &tool, r#"["HEAD"]"#),
    ] {
        config.push_str(&format!(
            "\n[[repo]]\nurl = {:?}\nid = {id:?}\nrefs = {refs}\n",
            repo.url()
        ));
    }
    let t = TestRoot::with_config(tmp.path().join("root"), &config).in_vault("person/alex");
    let notes = write_vault(
        &t,
        &payments.head(),
        &web.head(),
        &tool.head(),
        &local.head(),
    );
    (
        Fixture {
            _tmp: tmp,
            payments,
            web,
            tool,
            local,
            t,
        },
        notes,
    )
}

fn sync(t: &TestRoot) {
    let lease = wait_for_lease(&t.root);
    let report = sync_all(&t.root, &lease, &SyncOptions::default()).unwrap();
    assert!(report.ok(), "{report:#?}");
}

/// A session of the person of the fixture, who reads the vault its notes are in.
fn session(f: &Fixture) -> Ctx {
    testkit::open(f.t.root.clone(), Some(PRINCIPAL.to_string()), false).unwrap()
}

fn synced() -> (Fixture, BTreeMap<&'static str, String>, Ctx) {
    let (f, notes) = fixture();
    sync(&f.t);
    let ctx = session(&f);
    (f, notes, ctx)
}

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

/// The size of a response as `budget_tokens` counts it.
fn tokens(value: &Value) -> u64 {
    serde_json::to_vec(value).unwrap().len().div_ceil(4) as u64
}

/// The lists of a response that the budget may cut.
const LISTS: [&str; 8] = [
    "children",
    "notes",
    "languages",
    "manifests",
    "entry_points",
    "routes",
    "top_modules",
    "owners",
];

fn len(value: &Value, list: &str) -> usize {
    value
        .get(list)
        .and_then(Value::as_array)
        .map_or(0, Vec::len)
}

/// Calls `map` and checks what holds for every answer: it reads back into the
/// contract's type without loss, and it is within its budget unless nothing is left to
/// cut.
fn ask(ctx: &mut Ctx, args: Value) -> Value {
    let value = call_tool(ctx, "map", &args).unwrap_or_else(|e| panic!("map {args}: {e}"));
    let typed: MapResult = serde_json::from_value(value.clone())
        .unwrap_or_else(|e| panic!("map {args}: not a MapResult: {e}"));
    assert_eq!(serde_json::to_value(&typed).unwrap(), value, "map {args}");
    let budget = args
        .get("budget_tokens")
        .and_then(Value::as_u64)
        .unwrap_or(2000);
    assert!(
        tokens(&value) <= budget || LISTS.iter().all(|list| len(&value, list) == 0),
        "map {args}: {} tokens",
        tokens(&value)
    );
    value
}

fn fails(ctx: &mut Ctx, args: Value) -> Error {
    match call_tool(ctx, "map", &args) {
        Ok(value) => panic!("map {args} was answered: {value}"),
        Err(e) => e,
    }
}

fn field_of(e: &Error) -> String {
    assert_eq!(e.code(), "invalid_argument", "{e}");
    e.to_json()["error"]["field"].as_str().unwrap().to_string()
}

/// The files of a commit as git lists them: path and size.
fn git_files(repo: &TestRepo, rev: &str) -> BTreeMap<String, u64> {
    repo.git(&["ls-tree", "-r", "-l", rev])
        .lines()
        .map(|line| {
            let (meta, path) = line.split_once('\t').unwrap();
            let size = meta.split_whitespace().nth(3).unwrap().parse().unwrap();
            (path.to_string(), size)
        })
        .collect()
}

/// The children `map` must list for `dir` of a repository with these files, worked out
/// here from the paths: in name order, a directory with everything below it.
fn expected_children(files: &BTreeMap<String, u64>, repo: &str, dir: &str) -> Value {
    let mut found: BTreeMap<String, (&str, u64, u64)> = BTreeMap::new();
    for (path, size) in files {
        let rest = if dir.is_empty() {
            path.as_str()
        } else {
            match path.strip_prefix(dir).and_then(|r| r.strip_prefix('/')) {
                Some(rest) => rest,
                None => continue,
            }
        };
        let (name, kind) = match rest.split_once('/') {
            Some((name, _)) => (name, "dir"),
            None => (rest, "file"),
        };
        let entry = found.entry(name.to_string()).or_insert((kind, 0, 0));
        entry.1 += 1;
        entry.2 += size;
    }
    let base = if dir.is_empty() {
        repo.to_string()
    } else {
        format!("{repo}/{dir}")
    };
    found
        .into_iter()
        .map(|(name, (kind, files, bytes))| {
            json!({"node": format!("{base}/{name}"), "kind": kind, "files": files, "bytes": bytes})
        })
        .collect()
}

fn total(files: &BTreeMap<String, u64>) -> (u64, u64) {
    (files.len() as u64, files.values().sum())
}

/// The location of line `line` of a note, as `map.notes` gives it.
fn note_line(notes: &BTreeMap<&'static str, String>, path: &str, line: u32) -> Value {
    let text = &notes[path];
    let written = text.lines().nth(line as usize - 1).unwrap();
    json!({
        "vault": "person/alex",
        "note": path,
        "checksum": note_checksum(text.as_bytes()),
        "lines": [line, line],
        "line_id": line_id(written),
    })
}

fn note_lines(notes: &BTreeMap<&'static str, String>, lines: &[(&str, u32)]) -> Value {
    lines
        .iter()
        .map(|(path, line)| note_line(notes, path, *line))
        .collect()
}

const WEB_NOTE: &str = "architecture/web.md";
const PRICING: &str = "projects/pricing.md";
const TABLES: &str = "projects/tables.md";

/// The 40 lines of the tables note, which all cite `tool`.
fn table_lines() -> Vec<(&'static str, u32)> {
    (5..45).map(|line| (TABLES, line)).collect()
}

fn keys(value: &Value) -> Vec<&str> {
    value
        .as_object()
        .unwrap()
        .keys()
        .map(String::as_str)
        .collect()
}

fn code(repo: &str, path: &str, commit: &Oid) -> Value {
    json!({"repo": repo, "path": path, "commit": commit.to_hex()})
}

fn symbol(repo: &str, path: &str, commit: &Oid, lines: [u32; 2], name: &str) -> Value {
    json!({"repo": repo, "path": path, "commit": commit.to_hex(), "lines": lines, "symbol": name})
}

// ---------------------------------------------------------------------------
// The four kinds of node
// ---------------------------------------------------------------------------

#[test]
fn the_root_lists_hosts_and_repositories_of_one_segment() {
    let (f, notes, mut ctx) = synced();
    // Over the default budget of 2000, since each note location names its vault.
    let root = ask(&mut ctx, json!({"budget_tokens": 2500}));
    assert_eq!(root["node"], "");
    assert_eq!(root["kind"], "root");
    assert_eq!(root["truncated"], false);
    assert!(root.get("resolved").is_none(), "no one commit is described");
    assert_eq!(
        keys(&root),
        ["children", "kind", "node", "notes", "truncated", "vaults"]
    );
    // The vaults whose notes were looked in: those the caller reads (contract 7.6).
    assert_eq!(
        root["vaults"],
        json!(["agent/test-agent", "org", "person/alex"])
    );

    let (payments, web, tool, local) = (
        total(&git_files(&f.payments, "main")),
        total(&git_files(&f.web, "main")),
        total(&git_files(&f.tool, "main")),
        total(&git_files(&f.local, "main")),
    );
    assert_eq!(tool.0, 2 + GENERATED as u64);
    // A host is a group that adds up its repositories at their default heads; an id of
    // one segment is a repository at the top.
    assert_eq!(
        root["children"],
        json!([
            {"node": "example.test", "kind": "group",
             "files": payments.0 + web.0 + tool.0, "bytes": payments.1 + web.1 + tool.1},
            {"node": LOCAL, "kind": "repo", "files": local.0, "bytes": local.1},
        ])
    );

    // Every observation line anchored in a configured repository, by note path and
    // then line. The line without an anchor (7) and the line that only cites a
    // repository the config does not list (10) are not among them.
    let mut expected = vec![
        (WEB_NOTE, 5),
        (WEB_NOTE, 6),
        (WEB_NOTE, 7),
        (PRICING, 5),
        (PRICING, 6),
        (PRICING, 8),
        (PRICING, 9),
    ];
    expected.extend(table_lines());
    assert_eq!(root["notes"], note_lines(&notes, &expected));

    // The default node is the root, however it is spelled.
    for spelled in ["", "/", "//"] {
        assert_eq!(
            ask(&mut ctx, json!({"node": spelled, "budget_tokens": 2500})),
            root,
            "{spelled:?}"
        );
    }
    assert_eq!(
        ask(
            &mut ctx,
            json!({"verbosity": "concise", "budget_tokens": 2500})
        ),
        root
    );
}

#[test]
fn a_group_lists_the_next_segment_of_the_ids_below_it() {
    let (f, notes, mut ctx) = synced();
    let (payments, web, tool) = (
        total(&git_files(&f.payments, "main")),
        total(&git_files(&f.web, "main")),
        total(&git_files(&f.tool, "main")),
    );

    let host = ask(
        &mut ctx,
        json!({"node": "example.test", "budget_tokens": 2500}),
    );
    assert_eq!(host["node"], "example.test");
    assert_eq!(host["kind"], "group");
    assert!(host.get("resolved").is_none());
    assert_eq!(
        host["children"],
        json!([
            {"node": "example.test/acme", "kind": "group",
             "files": payments.0 + web.0, "bytes": payments.1 + web.1},
            {"node": "example.test/other", "kind": "group", "files": tool.0, "bytes": tool.1},
        ])
    );
    // Everything but the line that cites `local`.
    let mut expected = vec![
        (WEB_NOTE, 5),
        (WEB_NOTE, 6),
        (PRICING, 5),
        (PRICING, 6),
        (PRICING, 8),
        (PRICING, 9),
    ];
    expected.extend(table_lines());
    assert_eq!(host["notes"], note_lines(&notes, &expected));

    let org = ask(&mut ctx, json!({"node": "example.test/acme"}));
    assert_eq!(org["kind"], "group");
    assert_eq!(
        org["children"],
        json!([
            {"node": PAYMENTS, "kind": "repo", "files": payments.0, "bytes": payments.1},
            {"node": WEB, "kind": "repo", "files": web.0, "bytes": web.1},
        ])
    );
    // Line 8 of the pricing note cites two repositories of the organisation and is
    // listed once. `example.test/acme/claims` (line 10) is not configured.
    assert_eq!(
        org["notes"],
        note_lines(
            &notes,
            &[
                (WEB_NOTE, 5),
                (PRICING, 5),
                (PRICING, 6),
                (PRICING, 8),
                (PRICING, 9)
            ]
        )
    );

    let other = ask(&mut ctx, json!({"node": "example.test/other"}));
    assert_eq!(
        other["children"],
        json!([{"node": TOOL, "kind": "repo", "files": tool.0, "bytes": tool.1}])
    );
    let mut expected = vec![(WEB_NOTE, 6)];
    expected.extend(table_lines());
    assert_eq!(other["notes"], note_lines(&notes, &expected));

    // Slashes at the ends are not part of a node, and the answer names it without them.
    for spelled in [
        "/example.test/acme",
        "example.test/acme/",
        "/example.test/acme//",
    ] {
        assert_eq!(ask(&mut ctx, json!({"node": spelled})), org, "{spelled:?}");
    }
    // Each child's node is what to ask for next.
    for child in org["children"].as_array().unwrap() {
        let next = ask(&mut ctx, json!({"node": child["node"]}));
        assert_eq!(next["node"], child["node"]);
        assert_eq!(next["kind"], child["kind"]);
    }
}

#[test]
fn a_repository_lists_its_top_level_and_names_its_commit() {
    let (f, notes, mut ctx) = synced();
    let head = f.payments.head();
    let files = git_files(&f.payments, "main");

    let repo = ask(&mut ctx, json!({"node": PAYMENTS}));
    assert_eq!(repo["node"], PAYMENTS);
    assert_eq!(repo["kind"], "repo");
    assert_eq!(repo["truncated"], false);
    assert_eq!(
        keys(&repo),
        [
            "children",
            "kind",
            "node",
            "notes",
            "resolved",
            "truncated",
            "vaults"
        ]
    );
    // What the answer describes: the default ref, at its indexed head.
    assert_eq!(
        repo["resolved"],
        json!([{
            "input": "HEAD", "as": "ref", "repo": PAYMENTS, "ref": "refs/heads/main",
            "commit": head.to_hex(),
            "commit_time": format_rfc3339(BASE_TIME + 120 * DAY + 4 * 3600),
        }])
    );

    assert_eq!(repo["children"], expected_children(&files, PAYMENTS, ""));
    let listed: Vec<(&str, &str)> = repo["children"]
        .as_array()
        .unwrap()
        .iter()
        .map(|c| (c["node"].as_str().unwrap(), c["kind"].as_str().unwrap()))
        .collect();
    let at = |name: &str| format!("{PAYMENTS}/{name}");
    // By name, bytewise: the dot and the capitals come first, and directories are not
    // kept apart from files.
    assert_eq!(
        listed,
        [
            (at(".github").as_str(), "dir"),
            (at("Cargo.toml").as_str(), "file"),
            (at("README.md").as_str(), "file"),
            (at("assets").as_str(), "dir"),
            (at("docs").as_str(), "dir"),
            (at("openapi.yaml").as_str(), "file"),
            (at("src").as_str(), "dir"),
            (at("svc").as_str(), "dir"),
        ]
    );
    // A file counts itself; a directory counts everything below it; a binary file
    // counts like any other.
    let child = |name: &str| {
        repo["children"]
            .as_array()
            .unwrap()
            .iter()
            .find(|c| c["node"] == at(name))
            .unwrap()
            .clone()
    };
    assert_eq!(child("README.md")["files"], 1);
    assert_eq!(child("docs")["files"], 2);
    assert_eq!(
        child("docs")["bytes"],
        files["docs/guide.md"] + files["docs/api/intro.md"]
    );
    assert_eq!(child("assets")["bytes"], files["assets/logo.png"]);

    // Lines anchored anywhere in the repository: a symbol, a line span, a file, and
    // the repository as a whole at a commit.
    assert_eq!(
        repo["notes"],
        note_lines(
            &notes,
            &[(PRICING, 5), (PRICING, 6), (PRICING, 8), (PRICING, 9)]
        )
    );

    for (id, origin) in [(WEB, &f.web), (TOOL, &f.tool), (LOCAL, &f.local)] {
        let other = ask(&mut ctx, json!({"node": id, "budget_tokens": 20000}));
        assert_eq!(other["kind"], "repo");
        assert_eq!(
            other["children"],
            expected_children(&git_files(origin, "main"), id, ""),
            "{id}"
        );
        assert_eq!(other["resolved"][0]["commit"], origin.head().to_hex());
        assert_eq!(other["resolved"][0]["repo"], id);
    }
    assert_eq!(
        ask(&mut ctx, json!({"node": WEB}))["notes"],
        note_lines(&notes, &[(WEB_NOTE, 5), (PRICING, 8)])
    );
    assert_eq!(
        ask(&mut ctx, json!({"node": LOCAL}))["notes"],
        note_lines(&notes, &[(WEB_NOTE, 7)])
    );
}

#[test]
fn a_directory_lists_what_is_directly_inside_it() {
    let (f, notes, mut ctx) = synced();
    let files = git_files(&f.payments, "main");
    let head = f.payments.head();

    for dir in ["src", "docs", "docs/api", "svc", ".github", "assets"] {
        let node = format!("{PAYMENTS}/{dir}");
        let answer = ask(&mut ctx, json!({"node": node}));
        assert_eq!(answer["node"], node);
        assert_eq!(answer["kind"], "dir");
        assert_eq!(
            answer["children"],
            expected_children(&files, PAYMENTS, dir),
            "{dir}"
        );
        assert!(!answer["children"].as_array().unwrap().is_empty());
        // The same commit as the repository above it.
        assert_eq!(answer["resolved"][0]["commit"], head.to_hex());
        assert_eq!(answer["resolved"][0]["ref"], "refs/heads/main");
    }
    let docs = ask(&mut ctx, json!({"node": format!("{PAYMENTS}/docs")}));
    assert_eq!(
        docs["children"],
        json!([
            {"node": format!("{PAYMENTS}/docs/api"), "kind": "dir", "files": 1,
             "bytes": files["docs/api/intro.md"]},
            {"node": format!("{PAYMENTS}/docs/guide.md"), "kind": "file", "files": 1,
             "bytes": files["docs/guide.md"]},
        ])
    );

    // Notes at or below the directory only. The whole-commit anchor (line 9) is at
    // the repository, not below `src`.
    let notes_of = |ctx: &mut Ctx, dir: &str| {
        ask(ctx, json!({"node": format!("{PAYMENTS}/{dir}")}))["notes"].clone()
    };
    assert_eq!(
        notes_of(&mut ctx, "src"),
        note_lines(&notes, &[(PRICING, 5), (PRICING, 6)])
    );
    assert_eq!(
        notes_of(&mut ctx, "docs"),
        note_lines(&notes, &[(PRICING, 8)])
    );
    assert_eq!(notes_of(&mut ctx, "docs/api"), json!([]));
    assert_eq!(notes_of(&mut ctx, "svc"), json!([]));

    // A directory of 300 files, in name order.
    let gen_node = format!("{TOOL}/gen");
    let generated = ask(&mut ctx, json!({"node": gen_node, "budget_tokens": 20000}));
    assert_eq!(generated["truncated"], false);
    assert_eq!(
        generated["children"],
        expected_children(&git_files(&f.tool, "main"), TOOL, "gen")
    );
    let names: Vec<&str> = generated["children"]
        .as_array()
        .unwrap()
        .iter()
        .map(|c| c["node"].as_str().unwrap())
        .collect();
    assert_eq!(names.len(), GENERATED);
    assert!(names.windows(2).all(|pair| pair[0] < pair[1]));
    assert_eq!(generated["notes"], note_lines(&notes, &table_lines()));

    // A trailing slash is the same directory.
    assert_eq!(
        ask(&mut ctx, json!({"node": format!("{PAYMENTS}/docs/")})),
        docs
    );
}

#[test]
fn ref_picks_another_tracked_head() {
    let (f, notes, mut ctx) = synced();
    let release = f.payments.rev("release");
    let files = git_files(&f.payments, "release");
    assert_ne!(release, f.payments.head());

    for spelled in ["release", "refs/heads/release"] {
        let answer = ask(&mut ctx, json!({"node": PAYMENTS, "ref": spelled}));
        assert_eq!(
            answer["resolved"],
            json!([{
                "input": spelled, "as": "ref", "repo": PAYMENTS, "ref": "refs/heads/release",
                "commit": release.to_hex(),
                "commit_time": format_rfc3339(BASE_TIME + 120 * DAY + 3600),
            }])
        );
        assert_eq!(answer["children"], expected_children(&files, PAYMENTS, ""));
        // Anchors pin their own commits; the notes of a node do not depend on the ref.
        assert_eq!(
            answer["notes"],
            note_lines(
                &notes,
                &[(PRICING, 5), (PRICING, 6), (PRICING, 8), (PRICING, 9)]
            )
        );
    }
    // A directory only the branch has, and one only `main` has.
    let hotfix = format!("{PAYMENTS}/hotfix");
    let on_release = ask(&mut ctx, json!({"node": hotfix, "ref": "release"}));
    assert_eq!(on_release["kind"], "dir");
    assert_eq!(
        on_release["children"],
        expected_children(&files, PAYMENTS, "hotfix")
    );
    assert_eq!(fails(&mut ctx, json!({"node": hotfix})).code(), "not_found");
    assert_eq!(
        fails(
            &mut ctx,
            json!({"node": format!("{PAYMENTS}/docs"), "ref": "release"})
        )
        .code(),
        "not_found"
    );

    // The default ref, named: the same answer but for the input it echoes.
    let default = ask(&mut ctx, json!({"node": PAYMENTS}));
    for spelled in ["HEAD", "main", "refs/heads/main"] {
        let mut named = ask(&mut ctx, json!({"node": PAYMENTS, "ref": spelled}));
        assert_eq!(named["resolved"][0]["input"], spelled);
        named["resolved"][0]["input"] = json!("HEAD");
        assert_eq!(named, default, "{spelled}");
    }

    // A ref the repository does not track.
    let err = fails(&mut ctx, json!({"node": PAYMENTS, "ref": "feature"}));
    assert_eq!(err.code(), "not_found");
    assert!(err.to_string().contains("feature"), "{err}");
    // `web` has no branch `release`.
    assert_eq!(
        fails(&mut ctx, json!({"node": WEB, "ref": "release"})).code(),
        "not_found"
    );
    // Above the repositories there is nothing for a ref to apply to.
    for node in ["", "example.test", "example.test/acme"] {
        let err = fails(&mut ctx, json!({"node": node, "ref": "main"}));
        assert_eq!(field_of(&err), "ref", "{node:?}");
    }
}

// ---------------------------------------------------------------------------
// detailed
// ---------------------------------------------------------------------------

const DETAILED: [&str; 7] = [
    "languages",
    "manifests",
    "entry_points",
    "routes",
    "top_modules",
    "churn",
    "owners",
];

fn rule(pattern: &str, owners: &[&str]) -> Value {
    json!({"pattern": pattern, "owners": owners})
}

#[test]
fn detailed_describes_a_repository() {
    let (f, _notes, mut ctx) = synced();
    let head = f.payments.head();
    let files = git_files(&f.payments, "main");
    let concise = ask(&mut ctx, json!({"node": PAYMENTS}));
    let detailed = ask(&mut ctx, json!({"node": PAYMENTS, "verbosity": "detailed"}));

    // Concise carries none of the detailed fields, and detailed changes none of the
    // others.
    for field in DETAILED {
        assert!(concise.get(field).is_none(), "{field}");
        assert!(detailed.get(field).is_some(), "{field}");
    }
    let mut without = detailed.clone();
    for field in DETAILED {
        without.as_object_mut().unwrap().remove(field);
    }
    assert_eq!(without, concise);

    // Bytes per recognised language, largest first. Markdown, TOML, YAML and the
    // binary file have no language.
    let rust = files["src/main.rs"] + files["src/price.rs"];
    let python = files["svc/app.py"] + files["svc/__main__.py"];
    assert!(rust > python);
    assert_eq!(
        detailed["languages"],
        json!([{"lang": "rust", "bytes": rust}, {"lang": "python", "bytes": python}])
    );
    assert_eq!(
        detailed["manifests"],
        json!([code(PAYMENTS, "Cargo.toml", &head)])
    );
    // In path order: the `main` function with its span, and the runnable module.
    assert_eq!(
        detailed["entry_points"],
        json!([
            symbol(PAYMENTS, "src/main.rs", &head, [5, 7], "main"),
            code(PAYMENTS, "svc/__main__.py", &head),
        ])
    );
    assert_eq!(
        detailed["routes"],
        json!([
            {"name": "/v1/payments", "method": "POST",
             "loc": {"repo": PAYMENTS, "path": "openapi.yaml", "commit": head.to_hex(), "lines": [7, 7]}},
            {"name": "/v1/payments/{}", "method": "GET",
             "loc": {"repo": PAYMENTS, "path": "openapi.yaml", "commit": head.to_hex(), "lines": [13, 13]}},
            {"name": "/health", "method": "GET",
             "loc": symbol(PAYMENTS, "svc/app.py", &head, [6, 6], "health")},
        ])
    );
    // Files that other files refer to: `main.rs` calls into `price.rs`, and
    // `__main__.py` imports `app.py`. Equal in-degree, so by path.
    assert_eq!(
        detailed["top_modules"],
        json!([
            {"path": "src/price.rs", "in_degree": 1},
            {"path": "svc/app.py", "in_degree": 1},
        ])
    );
    // Four commits by two authors in the 90 days up to the head commit's time. The
    // first commit is 120 days older than the rest and is not counted, although the
    // test runs years after all of them.
    assert_eq!(
        detailed["churn"],
        json!({"days": 90, "commits": 4, "authors": 2})
    );
    // Every rule of CODEOWNERS in file order, the one without owners included.
    assert_eq!(
        detailed["owners"],
        json!([
            rule("*", &["@acme/payments"]),
            rule("/docs/", &["@acme/writers", "grace@example.test"]),
            rule("/src/", &["@acme/core"]),
            rule("/svc/*.py", &["@acme/services"]),
            rule("/vendor/", &[]),
        ])
    );
    assert_eq!(detailed["truncated"], false);

    // Another head of the same repository: its own tree, history and owners.
    let release = f.payments.rev("release");
    let branch = ask(
        &mut ctx,
        json!({"node": PAYMENTS, "ref": "release", "verbosity": "detailed"}),
    );
    let on_branch = git_files(&f.payments, "release");
    assert_eq!(
        branch["languages"],
        json!([{"lang": "rust", "bytes": on_branch["src/main.rs"] + on_branch["src/price.rs"]
            + on_branch["hotfix/patch.rs"]}])
    );
    assert_eq!(
        branch["manifests"],
        json!([code(PAYMENTS, "Cargo.toml", &release)])
    );
    assert_eq!(
        branch["entry_points"],
        json!([symbol(PAYMENTS, "src/main.rs", &release, [5, 7], "main")])
    );
    assert_eq!(branch["routes"], json!([]));
    assert_eq!(
        branch["churn"],
        json!({"days": 90, "commits": 2, "authors": 1})
    );
    assert_eq!(branch["owners"], json!([rule("*", &["@acme/release"])]));

    // A repository without CODEOWNERS has no rules, which is not the same as no field.
    let web = ask(&mut ctx, json!({"node": WEB, "verbosity": "detailed"}));
    assert_eq!(web["owners"], json!([]));
    assert_eq!(web["routes"], json!([]));
    assert_eq!(
        web["manifests"],
        json!([code(WEB, "package.json", &f.web.head())])
    );
    assert_eq!(
        web["top_modules"],
        json!([{"path": "src/quote.js", "in_degree": 1}])
    );
    assert_eq!(
        web["churn"],
        json!({"days": 90, "commits": 1, "authors": 1})
    );
}

#[test]
fn detailed_describes_a_directory() {
    let (f, _notes, mut ctx) = synced();
    let head = f.payments.head();
    let files = git_files(&f.payments, "main");
    let detailed = |ctx: &mut Ctx, dir: &str| {
        ask(
            ctx,
            json!({"node": format!("{PAYMENTS}/{dir}"), "verbosity": "detailed"}),
        )
    };

    let src = detailed(&mut ctx, "src");
    assert_eq!(src["kind"], "dir");
    assert_eq!(
        src["languages"],
        json!([{"lang": "rust", "bytes": files["src/main.rs"] + files["src/price.rs"]}])
    );
    assert_eq!(src["manifests"], json!([]), "Cargo.toml is above src");
    assert_eq!(
        src["entry_points"],
        json!([symbol(PAYMENTS, "src/main.rs", &head, [5, 7], "main")])
    );
    assert_eq!(src["routes"], json!([]));
    assert_eq!(
        src["top_modules"],
        json!([{"path": "src/price.rs", "in_degree": 1}])
    );
    // The two commits that changed something under src, both by one author.
    assert_eq!(
        src["churn"],
        json!({"days": 90, "commits": 2, "authors": 1})
    );
    // The rules that can apply under src, still in file order.
    assert_eq!(
        src["owners"],
        json!([
            rule("*", &["@acme/payments"]),
            rule("/src/", &["@acme/core"])
        ])
    );

    let svc = detailed(&mut ctx, "svc");
    assert_eq!(
        svc["languages"],
        json!([{"lang": "python", "bytes": files["svc/app.py"] + files["svc/__main__.py"]}])
    );
    assert_eq!(
        svc["entry_points"],
        json!([code(PAYMENTS, "svc/__main__.py", &head)])
    );
    assert_eq!(
        svc["routes"],
        json!([{"name": "/health", "method": "GET",
                "loc": symbol(PAYMENTS, "svc/app.py", &head, [6, 6], "health")}])
    );
    assert_eq!(
        svc["top_modules"],
        json!([{"path": "svc/app.py", "in_degree": 1}])
    );
    assert_eq!(
        svc["churn"],
        json!({"days": 90, "commits": 1, "authors": 1})
    );
    assert_eq!(
        svc["owners"],
        json!([
            rule("*", &["@acme/payments"]),
            rule("/svc/*.py", &["@acme/services"])
        ])
    );

    // `docs` changed in the first commit, outside the window, and once inside it.
    let docs = detailed(&mut ctx, "docs");
    assert_eq!(docs["languages"], json!([]));
    assert_eq!(
        docs["churn"],
        json!({"days": 90, "commits": 1, "authors": 1})
    );
    assert_eq!(
        docs["owners"],
        json!([
            rule("*", &["@acme/payments"]),
            rule("/docs/", &["@acme/writers", "grace@example.test"])
        ])
    );
    for field in ["manifests", "entry_points", "routes", "top_modules"] {
        assert_eq!(docs[field], json!([]), "{field}");
    }
}

#[test]
fn detailed_above_the_repositories_adds_them_up() {
    let (f, _notes, mut ctx) = synced();
    let (payments, web, tool) = (f.payments.head(), f.web.head(), f.tool.head());
    let files = git_files(&f.payments, "main");
    let web_files = git_files(&f.web, "main");
    let tool_files = git_files(&f.tool, "main");
    let rust = files["src/main.rs"] + files["src/price.rs"];
    let python = files["svc/app.py"] + files["svc/__main__.py"];
    let javascript = web_files["src/app.js"] + web_files["src/quote.js"];
    let go = tool_files["main.go"];

    let root = ask(
        &mut ctx,
        json!({"verbosity": "detailed", "budget_tokens": 20000}),
    );
    assert_eq!(root["kind"], "root");
    assert_eq!(
        root["languages"],
        json!([
            {"lang": "rust", "bytes": rust},
            {"lang": "javascript", "bytes": javascript},
            {"lang": "python", "bytes": python},
            {"lang": "go", "bytes": go},
        ])
    );
    // By repository, then path; each location says which repository and commit.
    assert_eq!(
        root["manifests"],
        json!([
            code(PAYMENTS, "Cargo.toml", &payments),
            code(WEB, "package.json", &web),
            code(TOOL, "go.mod", &tool),
        ])
    );
    assert_eq!(
        root["entry_points"],
        json!([
            symbol(PAYMENTS, "src/main.rs", &payments, [5, 7], "main"),
            code(PAYMENTS, "svc/__main__.py", &payments),
            code(WEB, "src/app.js", &web),
            symbol(WEB, "src/app.js", &web, [3, 5], "main"),
            symbol(TOOL, "main.go", &tool, [5, 7], "main"),
        ])
    );
    assert_eq!(root["routes"].as_array().unwrap().len(), 3);
    assert_eq!(root["routes"][2]["name"], "/health");
    // What describes one repository at one head has no place above one.
    for field in ["top_modules", "churn", "owners"] {
        assert!(root.get(field).is_none(), "{field}");
    }
    assert!(root.get("resolved").is_none());

    let org = ask(
        &mut ctx,
        json!({"node": "example.test/acme", "verbosity": "detailed", "budget_tokens": 20000}),
    );
    assert_eq!(org["kind"], "group");
    assert_eq!(
        org["languages"],
        json!([
            {"lang": "rust", "bytes": rust},
            {"lang": "javascript", "bytes": javascript},
            {"lang": "python", "bytes": python},
        ])
    );
    assert_eq!(
        org["manifests"],
        json!([
            code(PAYMENTS, "Cargo.toml", &payments),
            code(WEB, "package.json", &web)
        ])
    );
    assert_eq!(org["entry_points"].as_array().unwrap().len(), 4);
    assert_eq!(org["routes"], root["routes"]);

    let other = ask(
        &mut ctx,
        json!({"node": "example.test/other", "verbosity": "detailed"}),
    );
    assert_eq!(other["languages"], json!([{"lang": "go", "bytes": go}]));
    assert_eq!(other["routes"], json!([]));
}

// ---------------------------------------------------------------------------
// The budget
// ---------------------------------------------------------------------------

/// `whole` with every list cut to its first `n` items, as the tool must cut it.
fn cut_to(whole: &Value, n: usize) -> Value {
    let longest = LISTS.iter().map(|list| len(whole, list)).max().unwrap();
    let mut cut = whole.clone();
    for list in LISTS {
        if let Some(items) = cut.get_mut(list).and_then(Value::as_array_mut) {
            items.truncate(n);
        }
    }
    cut["truncated"] = json!(n < longest);
    cut
}

#[test]
fn the_budget_cuts_the_lists_children_first_and_says_so() {
    let (_f, _notes, mut ctx) = synced();
    let gen_node = format!("{TOOL}/gen");
    let whole = ask(&mut ctx, json!({"node": gen_node, "budget_tokens": 20000}));
    assert_eq!(whole["truncated"], false);
    assert_eq!(len(&whole, "children"), GENERATED);
    assert_eq!(len(&whole, "notes"), 40);
    let needed = tokens(&whole);
    assert!(needed > 5000 && needed < 20000, "{needed}");

    let mut last = 0;
    for budget in [
        200,
        201,
        260,
        400,
        1000,
        2000,
        3000,
        5000,
        needed - 1,
        needed,
    ] {
        let answer = ask(&mut ctx, json!({"node": gen_node, "budget_tokens": budget}));
        let kept = len(&answer, "children");
        // The first items of each list, and of every list the same number or all.
        assert_eq!(answer, cut_to(&whole, kept), "budget {budget}");
        assert_eq!(len(&answer, "notes"), kept.min(40));
        assert!(tokens(&answer) <= budget, "budget {budget}");
        assert_eq!(answer["truncated"], kept < GENERATED, "budget {budget}");
        // The largest cut that fits: one more item of each list would not.
        if kept < GENERATED {
            assert!(
                tokens(&cut_to(&whole, kept + 1)) > budget,
                "budget {budget} keeps {kept}"
            );
        }
        assert!(kept >= last, "a larger budget never keeps less");
        last = kept;
        // What is not a list is never cut.
        assert_eq!(answer["resolved"], whole["resolved"]);
        // The same call, the same bytes.
        let again = ask(&mut ctx, json!({"node": gen_node, "budget_tokens": budget}));
        assert_eq!(
            serde_json::to_string(&again).unwrap(),
            serde_json::to_string(&answer).unwrap()
        );
    }
    assert_eq!(last, GENERATED, "the whole list fits the budget it needs");

    // The default budget is 2000 tokens.
    let default = ask(&mut ctx, json!({"node": gen_node}));
    assert_eq!(
        default,
        ask(&mut ctx, json!({"node": gen_node, "budget_tokens": 2000}))
    );
    assert_eq!(default["truncated"], true);
    assert!(len(&default, "children") > 10 && len(&default, "children") < 40);

    // A cut that only reaches the longer list is flagged all the same: three children
    // and the forty note lines that cite the repository.
    let tool = ask(&mut ctx, json!({"node": TOOL, "budget_tokens": 20000}));
    assert_eq!((len(&tool, "children"), len(&tool, "notes")), (3, 41));
    let small = ask(&mut ctx, json!({"node": TOOL, "budget_tokens": 500}));
    assert_eq!(small["truncated"], true);
    assert_eq!(len(&small, "children"), 3);
    assert_eq!(small, cut_to(&tool, len(&small, "notes")));
    assert!(len(&small, "notes") > 3 && len(&small, "notes") < 41);

    // At `detailed` the children and notes are kept first, and the detailed lists get
    // what is left of the budget; churn is not a list and is never cut.
    let detailed = ask(
        &mut ctx,
        json!({"verbosity": "detailed", "budget_tokens": 20000}),
    );
    assert_eq!(detailed["truncated"], false);
    let tight = ask(
        &mut ctx,
        json!({"verbosity": "detailed", "budget_tokens": 300}),
    );
    assert_eq!(tight["truncated"], true);
    assert!(tokens(&tight) <= 300);
    assert_eq!(
        tight["children"], detailed["children"],
        "the children all fit"
    );
    let kept = len(&tight, "notes");
    assert!(kept >= 1, "{kept}");
    // Each list is the first items of the whole one.
    for list in LISTS {
        let (cut, whole) = (&tight[list], &detailed[list]);
        if let (Some(cut), Some(whole)) = (cut.as_array(), whole.as_array()) {
            assert_eq!(cut[..], whole[..cut.len()], "{list}");
        }
    }
    // The detailed lists are cut to one length among themselves.
    let detail = len(&tight, "entry_points");
    assert!(detail < len(&detailed, "entry_points"));
    assert_eq!(
        len(&tight, "manifests"),
        detail.min(len(&detailed, "manifests"))
    );

    // The smallest budget: one item of every list would not fit, and the children are
    // still listed, because they are what `map` is asked for.
    let repo = ask(
        &mut ctx,
        json!({"node": PAYMENTS, "verbosity": "detailed", "budget_tokens": 200}),
    );
    assert_eq!(repo["truncated"], true);
    assert_eq!(
        repo["churn"],
        json!({"days": 90, "commits": 4, "authors": 2})
    );
    assert!(len(&repo, "children") >= 1, "{repo}");
    for list in LISTS {
        assert!(len(&repo, list) <= len(&repo, "children"), "{list}");
    }
}

// ---------------------------------------------------------------------------
// Errors
// ---------------------------------------------------------------------------

#[test]
fn a_node_that_names_nothing_is_not_found() {
    let (_f, _notes, mut ctx) = synced();
    for unknown in [
        "github.com",
        "example.test/nobody",
        // Segments are whole.
        "example.test/ac",
        "example",
        "example.test/acme/pay",
        "example.test/acme/claims",
        "loc",
        // A repository id without its host.
        "acme/payments",
        "payments",
    ] {
        let err = fails(&mut ctx, json!({"node": unknown}));
        assert_eq!(err.code(), "not_found", "{unknown:?}: {err}");
        assert_eq!(err.to_json()["error"]["code"], "not_found");
    }
    for missing in [
        "nowhere",
        "sr",
        "src/pri",
        "src/price.rs/quote",
        "docs/api/v2",
        "src//price.rs",
        "./src",
        "src/../docs",
        "SRC",
    ] {
        let err = fails(&mut ctx, json!({"node": format!("{PAYMENTS}/{missing}")}));
        assert_eq!(err.code(), "not_found", "{missing:?}: {err}");
    }
    // Odd input is an answer like any other, never a panic.
    let long_dir = format!("{PAYMENTS}/{}", "deep/".repeat(3000));
    let long_name = "x".repeat(50_000);
    for odd in [
        "\u{0}",
        "%",
        "example.test\\acme\\payments",
        "example.test/acme/payments\u{0}",
        "example.test/acme/payments/\u{1F600}/\u{e9}",
        "example.test/acme/payments/src%2Fprice.rs",
        "example.test/acme/payments/*",
        "example.test/*/payments",
        " example.test",
        "example.test/acme/payments/src\n",
        long_dir.as_str(),
        long_name.as_str(),
    ] {
        let err = fails(&mut ctx, json!({"node": odd, "verbosity": "detailed"}));
        assert_eq!(err.code(), "not_found", "{:?}", &odd[..odd.len().min(40)]);
    }
    // A file is there, and is not something map describes.
    for file in [
        "Cargo.toml",
        "src/price.rs",
        "docs/api/intro.md",
        "assets/logo.png",
    ] {
        let err = fails(&mut ctx, json!({"node": format!("{PAYMENTS}/{file}")}));
        assert_eq!(field_of(&err), "node", "{file}");
    }
    assert_eq!(
        field_of(&fails(
            &mut ctx,
            json!({"node": format!("{LOCAL}/notes.txt")})
        )),
        "node"
    );
    // Nothing was served by any of it.
    assert!(ctx.read_set.tools.is_empty());
    assert!(ctx.read_set.notes.is_empty());
}

#[test]
fn malformed_calls_are_refused_before_the_tool_runs() {
    let (_f, _notes, mut ctx) = synced();
    for (args, field) in [
        (json!({"budget_tokens": 199}), "budget_tokens"),
        (json!({"budget_tokens": 20001}), "budget_tokens"),
        (json!({"budget_tokens": "large"}), "budget_tokens"),
        (json!({"budget_tokens": 2000.5}), "budget_tokens"),
        (json!({"node": 7}), "node"),
        (json!({"node": [PAYMENTS]}), "node"),
        (json!({"node": PAYMENTS, "ref": ""}), "ref"),
        (json!({"node": PAYMENTS, "ref": 3}), "ref"),
        (json!({"verbosity": "loud"}), "verbosity"),
        (json!({"cursor": "abc"}), "cursor"),
        (json!({"limit": 5}), "limit"),
        (json!({"repo": [PAYMENTS]}), "repo"),
        (json!({"path": "src"}), "path"),
    ] {
        let err = fails(&mut ctx, args.clone());
        assert_eq!(field_of(&err), field, "{args}");
    }
    // The bounds themselves are accepted.
    ask(&mut ctx, json!({"budget_tokens": 200}));
    ask(&mut ctx, json!({"budget_tokens": 20000}));
    ask(&mut ctx, json!({"budget_tokens": 2000.0}));
    assert_eq!(ctx.read_set.tools.get("map"), Some(&3));
}

#[test]
fn what_is_not_indexed_yet_is_not_answered_as_empty() {
    let (f, _notes) = fixture();
    let mut ctx = session(&f);
    // Before the first sync there is no catalog, so the notes of a node are unknown.
    for node in ["", "example.test", PAYMENTS] {
        let err = fails(&mut ctx, json!({"node": node}));
        assert_eq!(err.code(), "not_indexed", "{node:?}: {err}");
    }
    // A node that names nothing is still told so.
    assert_eq!(
        fails(&mut ctx, json!({"node": "github.com"})).code(),
        "not_found"
    );

    // One repository is indexed, the others are configured and not fetched yet.
    {
        let lease = wait_for_lease(&f.t.root);
        let report = sync_all(
            &f.t.root,
            &lease,
            &SyncOptions {
                fetch: true,
                repo: Some(PAYMENTS.to_string()),
            },
        )
        .unwrap();
        assert!(report.ok(), "{report:#?}");
    }
    let payments = total(&git_files(&f.payments, "main"));
    let root = ask(&mut ctx, json!({}));
    // Every configured repository is on the map; what is not indexed counts nothing.
    assert_eq!(
        root["children"],
        json!([
            {"node": "example.test", "kind": "group", "files": payments.0, "bytes": payments.1},
            {"node": LOCAL, "kind": "repo", "files": 0, "bytes": 0},
        ])
    );
    let org = ask(&mut ctx, json!({"node": "example.test/acme"}));
    assert_eq!(
        org["children"],
        json!([
            {"node": PAYMENTS, "kind": "repo", "files": payments.0, "bytes": payments.1},
            {"node": WEB, "kind": "repo", "files": 0, "bytes": 0},
        ])
    );
    // Asked for by itself, such a repository is an error and not an empty tree.
    for node in [
        WEB.to_string(),
        format!("{WEB}/src"),
        TOOL.to_string(),
        LOCAL.to_string(),
    ] {
        let err = fails(&mut ctx, json!({"node": node, "verbosity": "detailed"}));
        assert_eq!(err.code(), "not_indexed", "{node}: {err}");
    }
    assert_eq!(ask(&mut ctx, json!({"node": PAYMENTS}))["kind"], "repo");
    // Detailed above the repositories describes the ones that are indexed.
    let detailed = ask(
        &mut ctx,
        json!({"verbosity": "detailed", "budget_tokens": 20000}),
    );
    assert_eq!(
        detailed["manifests"],
        json!([code(PAYMENTS, "Cargo.toml", &f.payments.head())])
    );
    assert_eq!(len(&detailed, "languages"), 2);

    // The rest arrives, and the same session sees it.
    sync(&f.t);
    let web = total(&git_files(&f.web, "main"));
    let org = ask(&mut ctx, json!({"node": "example.test/acme"}));
    assert_eq!(org["children"][1]["files"], web.0);
    assert_eq!(ask(&mut ctx, json!({"node": WEB}))["kind"], "repo");
}

// ---------------------------------------------------------------------------
// Rebuild, a moving head, and the read-set
// ---------------------------------------------------------------------------

/// A set of calls that covers every kind of node, both verbosity levels, `ref` and a
/// budget that cuts.
fn battery() -> Vec<Value> {
    vec![
        json!({}),
        json!({"verbosity": "detailed", "budget_tokens": 20000}),
        json!({"verbosity": "detailed", "budget_tokens": 250}),
        json!({"node": "example.test"}),
        json!({"node": "example.test/acme", "verbosity": "detailed"}),
        json!({"node": "example.test/other", "budget_tokens": 600}),
        json!({"node": PAYMENTS}),
        json!({"node": PAYMENTS, "verbosity": "detailed"}),
        json!({"node": PAYMENTS, "ref": "release", "verbosity": "detailed"}),
        json!({"node": format!("{PAYMENTS}/src"), "verbosity": "detailed"}),
        json!({"node": format!("{PAYMENTS}/docs")}),
        json!({"node": format!("{PAYMENTS}/hotfix"), "ref": "release"}),
        json!({"node": WEB, "verbosity": "detailed"}),
        json!({"node": TOOL, "verbosity": "detailed", "budget_tokens": 20000}),
        json!({"node": format!("{TOOL}/gen"), "budget_tokens": 300}),
        json!({"node": format!("{TOOL}/gen"), "budget_tokens": 20000}),
        json!({"node": LOCAL, "verbosity": "detailed"}),
    ]
}

fn answers(ctx: &mut Ctx) -> Vec<String> {
    battery()
        .into_iter()
        .map(|args| {
            let answer = ask(ctx, args.clone());
            format!("{args} => {}", serde_json::to_string(&answer).unwrap())
        })
        .collect()
}

#[test]
fn answers_are_byte_identical_after_the_index_is_deleted_and_rebuilt() {
    let (f, _notes, mut ctx) = synced();
    let before = answers(&mut ctx);
    assert_eq!(before.len(), battery().len());

    // `rm -rf index/`, under a session that has its files open.
    std::fs::remove_dir_all(f.t.root.index_dir()).unwrap();
    assert_eq!(fails(&mut ctx, json!({})).code(), "not_indexed");
    assert_eq!(
        fails(&mut ctx, json!({"node": PAYMENTS})).code(),
        "not_indexed"
    );

    // Rebuilt from the mirrors alone, without asking the remotes.
    {
        let lease = wait_for_lease(&f.t.root);
        let report = sync_all(
            &f.t.root,
            &lease,
            &SyncOptions {
                fetch: false,
                repo: None,
            },
        )
        .unwrap();
        assert!(report.ok(), "{report:#?}");
    }
    let after = answers(&mut ctx);
    for (old, new) in before.iter().zip(&after) {
        assert_eq!(old, new);
    }
    // And for a session that starts on the rebuilt index.
    let mut fresh = session(&f);
    assert_eq!(answers(&mut fresh), before);

    // No answer carries an integer id of the index or a time of indexing: the only
    // numbers are counts, lines and bytes, and they compared equal above. Spot-check
    // the keys of one answer against the contract's shape.
    let repo = ask(&mut ctx, json!({"node": PAYMENTS, "verbosity": "detailed"}));
    assert_eq!(
        keys(&repo),
        [
            "children",
            "churn",
            "entry_points",
            "kind",
            "languages",
            "manifests",
            "node",
            "notes",
            "owners",
            "resolved",
            "routes",
            "top_modules",
            "truncated",
            "vaults"
        ]
    );
    assert_eq!(
        keys(&repo["children"][0]),
        ["bytes", "files", "kind", "node"]
    );
    assert_eq!(
        keys(&repo["resolved"][0]),
        ["as", "commit", "commit_time", "input", "ref", "repo"]
    );
}

#[test]
fn the_next_answer_of_a_session_follows_a_push() {
    let (mut f, notes, mut ctx) = synced();
    let first = f.payments.head();
    let before = ask(&mut ctx, json!({"node": PAYMENTS, "verbosity": "detailed"}));
    assert_eq!(before["resolved"][0]["commit"], first.to_hex());
    let src_before = ask(&mut ctx, json!({"node": format!("{PAYMENTS}/src")}));
    let org_before = ask(&mut ctx, json!({"node": "example.test/acme"}));

    f.payments.write(
        "src/tax.rs",
        "pub fn tax(cents: u32) -> u32 {\n    cents / 5\n}\n",
    );
    f.payments.remove("svc");
    let second = f.payments.commit("Add tax and drop the HTTP service");
    // Pushed and not indexed yet: the answer still describes the indexed head.
    assert_eq!(
        ask(&mut ctx, json!({"node": PAYMENTS, "verbosity": "detailed"})),
        before
    );
    sync(&f.t);

    let files = git_files(&f.payments, "main");
    let after = ask(&mut ctx, json!({"node": PAYMENTS, "verbosity": "detailed"}));
    assert_eq!(after["resolved"][0]["commit"], second.to_hex());
    assert_eq!(after["children"], expected_children(&files, PAYMENTS, ""));
    assert_eq!(
        after["entry_points"],
        json!([symbol(PAYMENTS, "src/main.rs", &second, [5, 7], "main")])
    );
    assert_eq!(after["routes"].as_array().unwrap().len(), 2);
    assert_eq!(
        after["churn"],
        json!({"days": 90, "commits": 5, "authors": 2})
    );
    let src = ask(&mut ctx, json!({"node": format!("{PAYMENTS}/src")}));
    assert_ne!(src, src_before);
    assert_eq!(src["children"], expected_children(&files, PAYMENTS, "src"));
    assert_eq!(src["children"].as_array().unwrap().len(), 3);
    // A directory that is gone is gone from the map, and the group above adds up the
    // new head.
    assert_eq!(
        fails(&mut ctx, json!({"node": format!("{PAYMENTS}/svc")})).code(),
        "not_found"
    );
    let org = ask(&mut ctx, json!({"node": "example.test/acme"}));
    assert_ne!(org["children"][0], org_before["children"][0]);
    assert_eq!(org["children"][0]["files"], files.len());
    assert_eq!(org["children"][1], org_before["children"][1]);
    // The other ref did not move, and the notes are the vault's, which did not change.
    assert_eq!(
        ask(&mut ctx, json!({"node": PAYMENTS, "ref": "release"}))["resolved"][0]["commit"],
        f.payments.rev("release").to_hex()
    );
    assert_eq!(after["notes"], before["notes"]);
    assert_eq!(
        after["notes"],
        note_lines(
            &notes,
            &[(PRICING, 5), (PRICING, 6), (PRICING, 8), (PRICING, 9)]
        )
    );
}

#[test]
fn every_location_served_reaches_the_read_set() {
    let (f, notes, mut ctx) = synced();
    let head = f.payments.head();
    let checksum = |path: &str| note_checksum(notes[path].as_bytes());

    // A concise answer serves note lines: each note once, with the checksum served.
    let root = ask(&mut ctx, json!({}));
    let served = readset::collect(&root);
    assert!(served.code.is_empty() && served.commits.is_empty());
    assert_eq!(served.notes.len(), 3);
    let read: Vec<(&str, &str)> = ctx
        .read_set
        .notes
        .iter()
        .map(|n| (n.path.as_str(), n.checksum.as_str()))
        .collect();
    assert_eq!(
        read,
        [
            (WEB_NOTE, checksum(WEB_NOTE).as_str()),
            (PRICING, checksum(PRICING).as_str()),
            (TABLES, checksum(TABLES).as_str()),
        ]
    );
    assert!(ctx.read_set.code.is_empty());
    assert_eq!(ctx.read_set.tools.get("map"), Some(&1));

    // A detailed answer also serves code locations, at the granularity it gives them.
    // Children, counts and the `resolved` entry are not locations.
    let detailed = ask(&mut ctx, json!({"node": PAYMENTS, "verbosity": "detailed"}));
    let served = readset::collect(&detailed);
    let anchor = |rest: &str| format!("code://{PAYMENTS}/{rest}@{head}");
    let expected = [
        anchor("Cargo.toml"),
        anchor("openapi.yaml#L13"),
        anchor("openapi.yaml#L7"),
        anchor("src/main.rs#main"),
        anchor("svc/__main__.py"),
        anchor("svc/app.py#health"),
    ];
    assert_eq!(served.code.iter().cloned().collect::<Vec<_>>(), expected);
    assert!(served.commits.is_empty());
    assert_eq!(ctx.read_set.code, expected);
    assert!(ctx.read_set.commits.is_empty());
    assert_eq!(ctx.read_set.notes.len(), 3, "nothing is recorded twice");

    // What the budget cut was not served, so it is not recorded.
    let mut other = session(&f);
    // 243 and not 200 since each note location names its vault and the answer lists
    // the vaults it looked in (contract 7.6).
    let cut = ask(&mut other, json!({"budget_tokens": 243}));
    assert_eq!(cut["truncated"], true);
    // The three lines of the web note and the first of the pricing note fit.
    assert_eq!(
        cut["notes"],
        note_lines(
            &notes,
            &[(WEB_NOTE, 5), (WEB_NOTE, 6), (WEB_NOTE, 7), (PRICING, 5)]
        )
    );
    let read: Vec<&str> = other
        .read_set
        .notes
        .iter()
        .map(|n| n.path.as_str())
        .collect();
    assert_eq!(read, [WEB_NOTE, PRICING], "the tables note was cut away");

    // A call that fails serves nothing and is not counted.
    fails(&mut ctx, json!({"node": "github.com"}));
    fails(&mut ctx, json!({"node": PAYMENTS, "ref": "feature"}));
    assert_eq!(ctx.read_set.tools.get("map"), Some(&2));
    assert_eq!(ctx.read_set.tools.len(), 1);
}

// ---------------------------------------------------------------------------
// Repository ids that share a prefix
// ---------------------------------------------------------------------------

#[test]
fn the_longest_repository_id_decides_what_a_node_is() {
    const TOOLS: &str = "example.test/acme/tools";
    const LINT: &str = "example.test/acme/tools/lint";
    let tmp = tempfile::tempdir().unwrap();
    let mut tools = TestRepo::init(tmp.path().join("upstream/tools"));
    tools.write("README.md", "# tools\n");
    // A directory of the outer repository with the name the inner id ends in.
    tools.write("lint/old.txt", "superseded\n");
    tools.write("lint-rules/a.txt", "rule a\n");
    tools.commit("Add the tools");
    let mut lint = TestRepo::init(tmp.path().join("upstream/lint"));
    lint.write("src/rules.rs", "pub fn rules() {}\n");
    lint.commit("Add the rules");
    let t = TestRoot::new(tmp.path().join("root"), &[(LINT, &lint), (TOOLS, &tools)]);
    sync(&t);
    let mut ctx = testkit::open(t.root.clone(), None, false).unwrap();
    let (outer, inner) = (
        total(&git_files(&tools, "main")),
        total(&git_files(&lint, "main")),
    );

    // The organisation lists both repositories, the inner one beside the outer.
    let org = ask(&mut ctx, json!({"node": "example.test/acme"}));
    assert_eq!(
        org["children"],
        json!([
            {"node": TOOLS, "kind": "repo", "files": outer.0, "bytes": outer.1},
            {"node": LINT, "kind": "repo", "files": inner.0, "bytes": inner.1},
        ])
    );
    let host = ask(&mut ctx, json!({"node": "example.test"}));
    assert_eq!(
        host["children"],
        json!([{"node": "example.test/acme", "kind": "group",
                "files": outer.0 + inner.0, "bytes": outer.1 + inner.1}])
    );

    // The node that is both a directory of the outer repository and the id of the
    // inner one is the inner repository.
    let answer = ask(&mut ctx, json!({"node": LINT}));
    assert_eq!(answer["kind"], "repo");
    assert_eq!(answer["resolved"][0]["repo"], LINT);
    assert_eq!(
        answer["children"],
        expected_children(&git_files(&lint, "main"), LINT, "")
    );
    let below = ask(&mut ctx, json!({"node": format!("{LINT}/src")}));
    assert_eq!(below["kind"], "dir");
    assert_eq!(below["resolved"][0]["repo"], LINT);
    // The outer repository still lists its own directory of that name, and a
    // directory that only shares characters with the inner id is the outer's.
    let outer_top = ask(&mut ctx, json!({"node": TOOLS}));
    assert_eq!(outer_top["resolved"][0]["repo"], TOOLS);
    assert_eq!(
        outer_top["children"],
        expected_children(&git_files(&tools, "main"), TOOLS, "")
    );
    let rules = ask(&mut ctx, json!({"node": format!("{TOOLS}/lint-rules")}));
    assert_eq!(rules["resolved"][0]["repo"], TOOLS);
    assert_eq!(rules["kind"], "dir");
    // The outer repository's own `lint` directory cannot be named: its node is the
    // inner repository. It is still counted, and listed as a child.
    assert!(
        outer_top["children"]
            .as_array()
            .unwrap()
            .iter()
            .any(|c| c["node"] == LINT && c["kind"] == "dir")
    );
}
