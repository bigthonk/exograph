//! The `symbol` tool through `mcp::call_tool`, on roots built for the purpose: every
//! parameter and op, both verbosity levels, paging to the end, each error the tool can
//! give, the order of the lists, `resolved`, the read-set, and the same bytes after the
//! index is deleted and rebuilt.

use std::collections::BTreeSet;

use exograph::Error;
use exograph::git::testkit::{BASE_TIME, STEP_SECONDS, TestRepo};
use exograph::mcp::types::SymbolResult;
use exograph::mcp::{Ctx, call_tool};
use exograph::store::testkit::{self, CONFIG_HEAD, TestRoot, wait_for_lease};
use exograph::store::{SyncOptions, sync_all};
use exograph::util::{Oid, format_rfc3339};
use serde_json::{Value, json};

const APP: &str = "example.test/acme/app";
const LIB: &str = "example.test/acme/lib";
const TOOL: &str = "example.test/other/tool";
/// Configured in one fixture and never fetched.
const ZETA: &str = "example.test/acme/zeta";

const PRICE_RS: &str = "/// A client.
pub struct Client {
    base: u32,
}

impl Client {
    pub fn new() -> Self {
        Client { base: 1 }
    }

    /// The price.
    pub fn price(&self) -> u32 {
        self.round()
    }

    fn round(&self) -> u32 {
        self.base
    }
}
";

/// `src/main.rs` as the `release` branch has it: nothing is audited yet.
const MAIN_RS_RELEASE: &str = "mod price;
use price::Client;

fn main() {
    let c = Client::new();
    report(&c);
}

fn report(c: &Client) {
    println!(\"{}\", c.price());
}
";

const MAIN_RS: &str = "mod price;
use price::Client;

fn main() {
    let c = Client::new();
    report(&c);
}

fn report(c: &Client) {
    println!(\"{}\", c.price());
    audit();
}

fn audit() {}
";

const CORE_PY: &str = "def price(units):
    return round_up(units * 2)


def round_up(value):
    return value


class Client:
    def price(self):
        return price(1)
";

const TOOL_JS: &str = "function main() {
  audit();
}

function audit() {}

main();
";

struct Fixture {
    _tmp: tempfile::TempDir,
    app: TestRepo,
    t: TestRoot,
    app_main: Oid,
    app_release: Oid,
    lib_head: Oid,
    tool_head: Oid,
}

/// Three repositories: a Rust one with a second tracked ref, a Python one that defines
/// some of the same names, and a JavaScript one under another organisation. With
/// `with_zeta`, a fourth that is configured and never fetched.
fn fixture(with_zeta: bool) -> Fixture {
    let tmp = tempfile::tempdir().unwrap();
    let mut app = TestRepo::init(tmp.path().join("upstream/app"));
    app.write("src/price.rs", PRICE_RS);
    app.write("src/main.rs", MAIN_RS_RELEASE);
    app.write("README.md", "# App\n");
    let app_release = app.commit("Add the client");
    app.branch("release");
    app.write("src/main.rs", MAIN_RS);
    let app_main = app.commit("Audit every report");

    let mut lib = TestRepo::init(tmp.path().join("upstream/lib"));
    lib.write("pricing/core.py", CORE_PY);
    let lib_head = lib.commit("Add prices");

    let mut tool = TestRepo::init(tmp.path().join("upstream/tool"));
    tool.write("main.js", TOOL_JS);
    let tool_head = tool.commit("Add the tool");

    let mut config = format!(
        "{CONFIG_HEAD}\n\
         [[repo]]\nurl = {:?}\nid = {APP:?}\nrefs = [\"HEAD\", \"release\"]\n\n\
         [[repo]]\nurl = {:?}\nid = {LIB:?}\n\n\
         [[repo]]\nurl = {:?}\nid = {TOOL:?}\n",
        app.url(),
        lib.url(),
        tool.url()
    );
    if with_zeta {
        config.push_str(&format!(
            "\n[[repo]]\nurl = {:?}\nid = {ZETA:?}\n",
            lib.url()
        ));
    }
    let t = TestRoot::with_config(tmp.path().join("root"), &config);
    let f = Fixture {
        _tmp: tmp,
        app,
        t,
        app_main,
        app_release,
        lib_head,
        tool_head,
    };
    sync(&f);
    f
}

/// Indexes the three repositories, and never the fourth.
fn sync(f: &Fixture) {
    let lease = wait_for_lease(&f.t.root);
    for id in [APP, LIB, TOOL] {
        let options = SyncOptions {
            fetch: true,
            repo: Some(id.to_string()),
        };
        let report = sync_all(&f.t.root, &lease, &options).unwrap();
        assert!(report.ok(), "{report:#?}");
    }
}

fn session(f: &Fixture) -> Ctx {
    testkit::open(f.t.root.clone(), None, false).unwrap()
}

fn symbol(ctx: &mut Ctx, args: Value) -> Value {
    match call_tool(ctx, "symbol", &args) {
        Ok(value) => {
            // Every answer is a `SymbolResult`, and holds nothing the type has no
            // field for.
            let typed: SymbolResult = serde_json::from_value(value.clone())
                .unwrap_or_else(|e| panic!("{args}: not a SymbolResult: {e}\n{value:#}"));
            assert_eq!(
                serde_json::to_value(&typed).unwrap(),
                value,
                "{args}: the answer does not round-trip through SymbolResult"
            );
            assert_ne!(
                typed.symbols.is_some(),
                typed.edges.is_some(),
                "{args}: exactly one of symbols and edges"
            );
            assert_eq!(typed.more, typed.cursor.is_some(), "{args}");
            value
        }
        Err(e) => panic!("symbol {args} failed: {e}"),
    }
}

fn failure(ctx: &mut Ctx, args: Value) -> Error {
    match call_tool(ctx, "symbol", &args) {
        Ok(value) => panic!("symbol {args} was answered: {value:#}"),
        Err(e) => e,
    }
}

fn field_of(e: &Error) -> String {
    assert_eq!(e.code(), "invalid_argument", "{e}");
    e.to_json()["error"]["field"].as_str().unwrap().to_string()
}

/// The last segment of a repository id: enough to tell the fixture's repositories apart.
fn short(repo: &Value) -> &str {
    repo.as_str().unwrap().rsplit('/').next().unwrap()
}

/// `repo path:first-last kind qname`.
fn show_symbol(s: &Value) -> String {
    format!(
        "{} {}:{}-{} {} {}",
        short(&s["loc"]["repo"]),
        s["loc"]["path"].as_str().unwrap(),
        s["loc"]["lines"][0],
        s["loc"]["lines"][1],
        s["kind"].as_str().unwrap(),
        s["loc"]["symbol"].as_str().unwrap()
    )
}

fn symbols(answer: &Value) -> Vec<String> {
    answer["symbols"]
        .as_array()
        .unwrap_or_else(|| panic!("no symbols in {answer:#}"))
        .iter()
        .map(show_symbol)
        .collect()
}

/// `repo path:line (symbol) -> path qname [kind resolver tier dN]`.
fn show_edge(e: &Value) -> String {
    assert_eq!(e["provenance"], "extracted", "{e}");
    assert_eq!(e["from"]["repo"], e["to"]["repo"], "{e}");
    assert_eq!(e["from"]["commit"], e["to"]["commit"], "{e}");
    assert_eq!(e["from"]["lines"][0], e["from"]["lines"][1], "{e}");
    format!(
        "{} {}:{} ({}) -> {} {} [{} {} {} d{}]",
        short(&e["from"]["repo"]),
        e["from"]["path"].as_str().unwrap(),
        e["from"]["lines"][0],
        e["from"]["symbol"].as_str().unwrap_or("-"),
        e["to"]["path"].as_str().unwrap(),
        e["to"]["symbol"].as_str().unwrap(),
        e["kind"].as_str().unwrap(),
        e["resolver"].as_str().unwrap(),
        e["tier"],
        e["depth"]
    )
}

fn edges(answer: &Value) -> Vec<String> {
    answer["edges"]
        .as_array()
        .unwrap_or_else(|| panic!("no edges in {answer:#}"))
        .iter()
        .map(show_edge)
        .collect()
}

/// The items of an answer, whichever list it has.
fn items(answer: &Value) -> Vec<Value> {
    answer["symbols"]
        .as_array()
        .or_else(|| answer["edges"].as_array())
        .unwrap_or_else(|| panic!("no list in {answer:#}"))
        .clone()
}

/// The answer to every page of a call, `limit` items at a time, following the cursors
/// to the end.
fn page_answers(ctx: &mut Ctx, args: &Value, limit: u64) -> Vec<Value> {
    let mut answers: Vec<Value> = Vec::new();
    let mut cursor: Option<String> = None;
    loop {
        let mut call = args.clone();
        call["limit"] = json!(limit);
        if let Some(cursor) = &cursor {
            call["cursor"] = json!(cursor);
        }
        let answer = symbol(ctx, call);
        let count = items(&answer).len() as u64;
        assert!(count <= limit, "{args}: a page over the limit");
        let more = answer["more"] == json!(true);
        if more {
            assert_eq!(count, limit, "{args}: a short page that says more");
            cursor = Some(answer["cursor"].as_str().unwrap().to_string());
        }
        answers.push(answer);
        if !more {
            return answers;
        }
        assert!(answers.len() < 2000, "{args}: paging does not end");
    }
}

/// Every page of a call put together: the items and the number of pages.
fn all_pages(ctx: &mut Ctx, args: &Value, limit: u64) -> (Vec<Value>, usize) {
    let answers = page_answers(ctx, args, limit);
    (answers.iter().flat_map(items).collect(), answers.len())
}

// ---------------------------------------------------------------------------
// definitions
// ---------------------------------------------------------------------------

#[test]
fn definitions_across_repositories_in_contract_order() {
    let f = fixture(false);
    let mut ctx = session(&f);

    // A bare name finds every symbol of that name, in every repository: by repository,
    // then path, then line.
    let all = symbol(&mut ctx, json!({"op": "definitions", "name": "price"}));
    assert_eq!(
        symbols(&all),
        [
            "app src/main.rs:1-1 module price",
            "app src/price.rs:12-14 method Client.price",
            "lib pricing/core.py:1-2 function price",
            "lib pricing/core.py:10-11 method Client.price",
        ]
    );
    assert_eq!(all["more"], false);
    assert_eq!(all["exhaustive"], false);
    assert!(all.get("cursor").is_none());
    assert!(all.get("edges").is_none());
    assert!(all.get("resolved").is_none(), "no ref was given");
    // Each location names the commit it was read at: the head of the default ref.
    let commits: Vec<&str> = all["symbols"]
        .as_array()
        .unwrap()
        .iter()
        .map(|s| s["loc"]["commit"].as_str().unwrap())
        .collect();
    let (app, lib) = (f.app_main.to_hex(), f.lib_head.to_hex());
    assert_eq!(commits, [&app, &app, &lib, &lib]);
    // Concise: nothing that only `detailed` adds.
    for s in all["symbols"].as_array().unwrap() {
        let keys: BTreeSet<&str> = s.as_object().unwrap().keys().map(String::as_str).collect();
        assert_eq!(keys, BTreeSet::from(["kind", "loc", "name"]), "{s}");
    }

    // A qualified name, in either spelling, and the tail of one.
    for name in ["Client.price", "Client::price"] {
        let found = symbol(&mut ctx, json!({"op": "definitions", "name": name}));
        assert_eq!(
            symbols(&found),
            [
                "app src/price.rs:12-14 method Client.price",
                "lib pricing/core.py:10-11 method Client.price",
            ],
            "{name}"
        );
    }
    // A default that is written out asks for nothing more.
    let same = symbol(
        &mut ctx,
        json!({"op": "definitions", "name": "price", "depth": 1, "limit": 20, "verbosity": "concise"}),
    );
    assert_eq!(same, all);
}

#[test]
fn definitions_detailed_carry_signature_parent_and_refs() {
    let f = fixture(false);
    let mut ctx = session(&f);
    let found = symbol(
        &mut ctx,
        json!({"op": "definitions", "name": "price", "verbosity": "detailed"}),
    );
    assert_eq!(
        found["symbols"],
        json!([
            {
                "loc": {"repo": APP, "path": "src/main.rs", "commit": f.app_main.to_hex(),
                        "lines": [1, 1], "symbol": "price"},
                "kind": "module", "name": "price", "signature": "mod price;", "refs": 0
            },
            {
                "loc": {"repo": APP, "path": "src/price.rs", "commit": f.app_main.to_hex(),
                        "lines": [12, 14], "symbol": "Client.price"},
                "kind": "method", "name": "price", "signature": "pub fn price(&self) -> u32",
                "parent": "Client", "refs": 1
            },
            {
                "loc": {"repo": LIB, "path": "pricing/core.py", "commit": f.lib_head.to_hex(),
                        "lines": [1, 2], "symbol": "price"},
                "kind": "function", "name": "price", "signature": "def price(units)", "refs": 1
            },
            {
                "loc": {"repo": LIB, "path": "pricing/core.py", "commit": f.lib_head.to_hex(),
                        "lines": [10, 11], "symbol": "Client.price"},
                "kind": "method", "name": "price", "signature": "def price(self)",
                "parent": "Client", "refs": 0
            }
        ])
    );
    // The detail does not change which symbols are listed, or their order.
    let concise = symbol(&mut ctx, json!({"op": "definitions", "name": "price"}));
    assert_eq!(symbols(&found), symbols(&concise));
}

#[test]
fn repo_path_and_kind_narrow_the_definitions() {
    let f = fixture(false);
    let mut ctx = session(&f);
    let mut find = |extra: Value| {
        let mut args = json!({"op": "definitions", "name": "price"});
        for (key, value) in extra.as_object().unwrap() {
            args[key] = value.clone();
        }
        symbols(&symbol(&mut ctx, args))
    };
    let app = [
        "app src/main.rs:1-1 module price",
        "app src/price.rs:12-14 method Client.price",
    ];
    let lib = [
        "lib pricing/core.py:1-2 function price",
        "lib pricing/core.py:10-11 method Client.price",
    ];
    let both = [app, lib].concat();

    // repo: an id, several ids in any order, a glob inside one segment.
    assert_eq!(find(json!({"repo": [APP]})), app);
    assert_eq!(find(json!({"repo": [LIB, APP]})), both);
    assert_eq!(find(json!({"repo": ["example.test/acme/*"]})), both);
    assert_eq!(find(json!({"repo": ["example.test/*/lib"]})), lib);
    assert_eq!(find(json!({"repo": ["example.test/acme/l*", APP]})), both);
    // A glob that also matches a repository without the name: it simply adds nothing.
    assert_eq!(find(json!({"repo": ["example.test/*/*"]})), both);

    // path: a directory, a file, a glob.
    assert_eq!(find(json!({"path": "src"})), app);
    assert_eq!(find(json!({"path": "src/price.rs"})), app[1..]);
    assert_eq!(find(json!({"path": "**/*.py"})), lib);
    assert_eq!(find(json!({"path": "*/*.rs"})), app);
    // The name is defined, only not there: an empty list, not an error.
    assert_eq!(find(json!({"path": "docs"})), [""; 0]);

    // kind: one or several.
    assert_eq!(find(json!({"kind": ["method"]})), [app[1], lib[1]]);
    assert_eq!(find(json!({"kind": ["function"]})), lib[..1]);
    assert_eq!(
        find(json!({"kind": ["module", "function"]})),
        [app[0], lib[0]]
    );
    assert_eq!(find(json!({"kind": ["struct"]})), [""; 0]);
    // All three together.
    assert_eq!(
        find(json!({"repo": ["example.test/acme/*"], "path": "pricing", "kind": ["method"]})),
        lib[1..]
    );
}

// ---------------------------------------------------------------------------
// references, callers, callees
// ---------------------------------------------------------------------------

#[test]
fn references_list_every_edge_with_its_resolver_and_tier() {
    let f = fixture(false);
    let mut ctx = session(&f);
    let found = symbol(&mut ctx, json!({"op": "references", "name": "Client"}));
    assert_eq!(
        edges(&found),
        [
            "app src/main.rs:2 (-) -> src/price.rs Client [import import 2 d1]",
            "app src/main.rs:9 (report) -> src/price.rs Client [type import 2 d1]",
            "app src/price.rs:6 (-) -> src/price.rs Client [type unique-name 3 d1]",
            "app src/price.rs:8 (Client.new) -> src/price.rs Client [type unique-name 3 d1]",
        ]
    );
    assert!(found.get("symbols").is_none());
    assert_eq!(found["more"], false);
    assert_eq!(
        found["exhaustive"], false,
        "no edge of this build is tier 1"
    );
    // An edge whose reference is in no symbol has a `from` without one; the far end
    // always names the definition and its span.
    let first = &found["edges"][0];
    assert_eq!(
        first["from"],
        json!({"repo": APP, "path": "src/main.rs", "commit": f.app_main.to_hex(), "lines": [2, 2]})
    );
    assert_eq!(
        first["to"],
        json!({"repo": APP, "path": "src/price.rs", "commit": f.app_main.to_hex(),
               "lines": [2, 4], "symbol": "Client"})
    );
    let keys: BTreeSet<&str> = first
        .as_object()
        .unwrap()
        .keys()
        .map(String::as_str)
        .collect();
    assert_eq!(
        keys,
        BTreeSet::from([
            "depth",
            "from",
            "kind",
            "provenance",
            "resolver",
            "tier",
            "to"
        ])
    );

    // `path` and `kind` say which definitions are meant, wherever the references are.
    let lib_only = symbol(
        &mut ctx,
        json!({"op": "references", "name": "price", "path": "pricing"}),
    );
    assert_eq!(
        edges(&lib_only),
        ["lib pricing/core.py:11 (Client.price) -> pricing/core.py price [call unique-name 3 d1]"]
    );
    let methods = symbol(
        &mut ctx,
        json!({"op": "references", "name": "price", "kind": ["method"]}),
    );
    assert_eq!(
        edges(&methods),
        ["app src/main.rs:10 (report) -> src/price.rs Client.price [call unique-name 3 d1]"]
    );
    // Of the selected repositories, the ones that define the name answer.
    let one = symbol(
        &mut ctx,
        json!({"op": "references", "name": "round_up", "repo": [TOOL, LIB]}),
    );
    assert_eq!(
        edges(&one),
        ["lib pricing/core.py:2 (price) -> pricing/core.py round_up [call unique-name 3 d1]"]
    );
    // A symbol that exists and that nothing refers to: an empty list.
    let unused = symbol(
        &mut ctx,
        json!({"op": "references", "name": "main", "repo": [APP]}),
    );
    assert_eq!(unused["edges"], json!([]));
    assert_eq!(unused["more"], false);
    assert_eq!(unused["exhaustive"], false);
}

#[test]
fn callers_and_callees_follow_depth_hops() {
    let f = fixture(false);
    let mut ctx = session(&f);
    let chain = [
        "app src/price.rs:13 (Client.price) -> src/price.rs Client.round [call unique-name 3 d1]",
        "app src/main.rs:10 (report) -> src/price.rs Client.price [call unique-name 3 d2]",
        "app src/main.rs:6 (main) -> src/main.rs report [call unique-name 3 d3]",
    ];
    // round <- price <- report <- main, one hop more with each depth; nothing calls
    // main, so depths 4 and 5 add nothing.
    for depth in 1..=5usize {
        let found = symbol(
            &mut ctx,
            json!({"op": "callers", "name": "Client.round", "depth": depth}),
        );
        assert_eq!(edges(&found), chain[..depth.min(3)], "depth {depth}");
    }
    // The default is one hop.
    let one = symbol(&mut ctx, json!({"op": "callers", "name": "Client.round"}));
    assert_eq!(edges(&one), chain[..1]);

    let out = [
        "app src/main.rs:5 (main) -> src/price.rs Client.new [call import 2 d1]",
        "app src/main.rs:6 (main) -> src/main.rs report [call unique-name 3 d1]",
        "app src/main.rs:10 (report) -> src/price.rs Client.price [call unique-name 3 d2]",
        "app src/main.rs:11 (report) -> src/main.rs audit [call unique-name 3 d2]",
        "app src/price.rs:13 (Client.price) -> src/price.rs Client.round [call unique-name 3 d3]",
    ];
    for (depth, count) in [(1, 2), (2, 4), (3, 5), (4, 5), (5, 5)] {
        let found = symbol(
            &mut ctx,
            json!({"op": "callees", "name": "main", "repo": [APP], "depth": depth}),
        );
        assert_eq!(edges(&found), out[..count], "depth {depth}");
    }

    // Callers follow call edges only: the import and the type references to Client are
    // references, not callers.
    let none = symbol(
        &mut ctx,
        json!({"op": "callers", "name": "Client", "repo": [APP]}),
    );
    assert_eq!(none["edges"], json!([]));
}

#[test]
fn edges_of_several_repositories_come_by_depth_then_repository() {
    let f = fixture(false);
    let mut ctx = session(&f);
    // `audit` is a function of app and of tool; `main` calls it in tool, `report` in
    // app, and `main` calls `report` there. Depth before repository: tool's first hop
    // comes before app's second.
    let found = symbol(
        &mut ctx,
        json!({"op": "callers", "name": "audit", "depth": 3}),
    );
    assert_eq!(
        edges(&found),
        [
            "app src/main.rs:11 (report) -> src/main.rs audit [call unique-name 3 d1]",
            "tool main.js:2 (main) -> main.js audit [call unique-name 3 d1]",
            "app src/main.rs:6 (main) -> src/main.rs report [call unique-name 3 d2]",
            "tool main.js:7 (-) -> main.js main [call unique-name 3 d2]",
        ]
    );
    assert_eq!(found["edges"][1]["from"]["commit"], f.tool_head.to_hex());

    // `price` is called in two repositories.
    let found = symbol(&mut ctx, json!({"op": "callers", "name": "price"}));
    assert_eq!(
        edges(&found),
        [
            "app src/main.rs:10 (report) -> src/price.rs Client.price [call unique-name 3 d1]",
            "lib pricing/core.py:11 (Client.price) -> pricing/core.py price [call unique-name 3 d1]",
        ]
    );
    // Whatever is asked, the list is in the contract's order.
    for (op, name, depth) in [
        ("references", "Client", 1),
        ("references", "price", 1),
        ("callers", "audit", 5),
        ("callers", "price", 5),
        ("callees", "main", 5),
        ("callees", "price", 5),
    ] {
        let mut args = json!({"op": op, "name": name, "limit": 200});
        if depth > 1 {
            args["depth"] = json!(depth);
        }
        let answer = symbol(&mut ctx, args);
        let keys: Vec<(u64, String, String, u64)> = items(&answer)
            .iter()
            .map(|e| {
                (
                    e["depth"].as_u64().unwrap(),
                    e["from"]["repo"].as_str().unwrap().to_string(),
                    e["from"]["path"].as_str().unwrap().to_string(),
                    e["from"]["lines"][0].as_u64().unwrap(),
                )
            })
            .collect();
        let mut sorted = keys.clone();
        sorted.sort();
        assert_eq!(keys, sorted, "{op} {name}");
        assert!(!keys.is_empty(), "{op} {name}");
    }
}

#[test]
fn detailed_edges_carry_the_source_line() {
    let f = fixture(false);
    let mut ctx = session(&f);
    let found = symbol(
        &mut ctx,
        json!({"op": "callers", "name": "audit", "depth": 2, "verbosity": "detailed"}),
    );
    let texts: Vec<&str> = found["edges"]
        .as_array()
        .unwrap()
        .iter()
        .map(|e| e["text"].as_str().unwrap())
        .collect();
    // The line at `from`, verbatim, with its indentation.
    assert_eq!(
        texts,
        ["    audit();", "  audit();", "    report(&c);", "main();"]
    );
    let concise = symbol(
        &mut ctx,
        json!({"op": "callers", "name": "audit", "depth": 2}),
    );
    assert_eq!(edges(&found), edges(&concise));
    for e in concise["edges"].as_array().unwrap() {
        assert!(e.get("text").is_none(), "{e}");
    }
    // Detail on a page in the middle of a list is the detail of those items.
    let page = symbol(
        &mut ctx,
        json!({"op": "callers", "name": "audit", "depth": 2, "limit": 2}),
    );
    let second = symbol(
        &mut ctx,
        json!({"op": "callers", "name": "audit", "depth": 2, "limit": 2,
               "cursor": page["cursor"], "verbosity": "detailed"}),
    );
    assert_eq!(
        second["edges"],
        json!(found["edges"].as_array().unwrap()[2..])
    );
}

// ---------------------------------------------------------------------------
// outline
// ---------------------------------------------------------------------------

#[test]
fn outline_lists_one_file_in_file_order() {
    let f = fixture(false);
    let mut ctx = session(&f);
    let found = symbol(
        &mut ctx,
        json!({"op": "outline", "repo": [APP], "path": "src/price.rs"}),
    );
    let whole = [
        "app src/price.rs:2-4 struct Client",
        "app src/price.rs:3-3 field Client.base",
        "app src/price.rs:7-9 method Client.new",
        "app src/price.rs:12-14 method Client.price",
        "app src/price.rs:16-18 method Client.round",
    ];
    assert_eq!(symbols(&found), whole);
    assert_eq!(found["more"], false);
    assert_eq!(found["exhaustive"], false);
    assert!(found.get("edges").is_none());

    // The path is one file, however it is spelled.
    let spelled = symbol(
        &mut ctx,
        json!({"op": "outline", "repo": [APP], "path": "./src//price.rs"}),
    );
    assert_eq!(spelled["symbols"], found["symbols"]);

    // kind filters the listed symbols.
    let methods = symbol(
        &mut ctx,
        json!({"op": "outline", "repo": [APP], "path": "src/price.rs", "kind": ["method", "field"]}),
    );
    assert_eq!(symbols(&methods), whole[1..]);

    // Detailed: signature, parent and the number of references.
    let detailed = symbol(
        &mut ctx,
        json!({"op": "outline", "repo": [APP], "path": "src/price.rs", "verbosity": "detailed"}),
    );
    assert_eq!(symbols(&detailed), whole);
    assert_eq!(
        detailed["symbols"][0],
        json!({
            "loc": {"repo": APP, "path": "src/price.rs", "commit": f.app_main.to_hex(),
                    "lines": [2, 4], "symbol": "Client"},
            "kind": "struct", "name": "Client", "signature": "pub struct Client", "refs": 4
        })
    );
    assert_eq!(
        detailed["symbols"][4],
        json!({
            "loc": {"repo": APP, "path": "src/price.rs", "commit": f.app_main.to_hex(),
                    "lines": [16, 18], "symbol": "Client.round"},
            "kind": "method", "name": "round", "signature": "fn round(&self) -> u32",
            "parent": "Client", "refs": 1
        })
    );

    // It pages like any list, in file order.
    for limit in [1, 2, 3, 5, 6] {
        let (paged, pages) = all_pages(
            &mut ctx,
            &json!({"op": "outline", "repo": [APP], "path": "src/price.rs", "verbosity": "detailed"}),
            limit,
        );
        assert_eq!(json!(paged), detailed["symbols"], "limit {limit}");
        assert_eq!(pages, 5usize.div_ceil(limit as usize), "limit {limit}");
    }

    // A file with no symbols is an empty outline.
    let readme = symbol(
        &mut ctx,
        json!({"op": "outline", "repo": [APP], "path": "README.md"}),
    );
    assert_eq!(readme["symbols"], json!([]));
    assert_eq!(readme["more"], false);
}

// ---------------------------------------------------------------------------
// ref and resolved
// ---------------------------------------------------------------------------

#[test]
fn ref_selects_a_tracked_ref_and_resolved_says_what_it_was() {
    let f = fixture(false);
    let mut ctx = session(&f);
    let release_time = format_rfc3339(BASE_TIME);
    let main_time = format_rfc3339(BASE_TIME + STEP_SECONDS);

    // The release branch has no `audit` yet: its outline ends with `report`.
    let outline = symbol(
        &mut ctx,
        json!({"op": "outline", "repo": [APP], "path": "src/main.rs", "ref": "release"}),
    );
    assert_eq!(
        symbols(&outline),
        [
            "app src/main.rs:1-1 module price",
            "app src/main.rs:4-7 function main",
            "app src/main.rs:9-11 function report",
        ]
    );
    assert_eq!(
        outline["resolved"],
        json!([{"input": "release", "as": "ref", "repo": APP, "ref": "refs/heads/release",
                "commit": f.app_release.to_hex(), "commit_time": release_time}])
    );
    for s in outline["symbols"].as_array().unwrap() {
        assert_eq!(s["loc"]["commit"], f.app_release.to_hex());
    }

    // Without a repository, the ones that track the ref answer, and `resolved` names
    // them: here only app.
    let report = symbol(
        &mut ctx,
        json!({"op": "callees", "name": "report", "ref": "release"}),
    );
    assert_eq!(
        edges(&report),
        ["app src/main.rs:10 (report) -> src/price.rs Client.price [call unique-name 3 d1]"]
    );
    assert_eq!(report["resolved"], outline["resolved"]);
    assert_eq!(report["edges"][0]["from"]["commit"], f.app_release.to_hex());

    // The full name of a ref, its short name and HEAD: one entry per repository that
    // answered, in repository order, each with the caller's own spelling as `input`.
    for (input, expected) in [
        ("main", "refs/heads/main"),
        ("refs/heads/main", "refs/heads/main"),
        ("HEAD", "refs/heads/main"),
    ] {
        let found = symbol(
            &mut ctx,
            json!({"op": "definitions", "name": "audit", "ref": input}),
        );
        assert_eq!(
            symbols(&found),
            [
                "app src/main.rs:14-14 function audit",
                "tool main.js:5-5 function audit",
            ],
            "{input}"
        );
        assert_eq!(
            found["resolved"],
            json!([
                {"input": input, "as": "ref", "repo": APP, "ref": expected,
                 "commit": f.app_main.to_hex(), "commit_time": main_time},
                {"input": input, "as": "ref", "repo": LIB, "ref": expected,
                 "commit": f.lib_head.to_hex(), "commit_time": release_time},
                {"input": input, "as": "ref", "repo": TOOL, "ref": expected,
                 "commit": f.tool_head.to_hex(), "commit_time": release_time},
            ]),
            "{input}"
        );
    }
    // No ref given: nothing to resolve, and the default ref is read.
    let default = symbol(&mut ctx, json!({"op": "definitions", "name": "audit"}));
    assert!(default.get("resolved").is_none());
    assert_eq!(default["symbols"][0]["loc"]["commit"], f.app_main.to_hex());

    // `audit` does not exist on release, and app is the only repository that tracks it.
    let e = failure(
        &mut ctx,
        json!({"op": "definitions", "name": "audit", "ref": "release"}),
    );
    assert_eq!(e.code(), "not_found");
    // A repository named outright must track the ref.
    let e = failure(
        &mut ctx,
        json!({"op": "definitions", "name": "price", "repo": [LIB], "ref": "release"}),
    );
    assert_eq!(e.code(), "not_found");
    assert!(e.to_string().contains("release"), "{e}");
    // Brought in by a glob it is left out instead.
    let found = symbol(
        &mut ctx,
        json!({"op": "definitions", "name": "price", "repo": ["example.test/acme/*"], "ref": "release"}),
    );
    assert_eq!(
        symbols(&found),
        [
            "app src/main.rs:1-1 module price",
            "app src/price.rs:12-14 method Client.price",
        ]
    );
    assert_eq!(found["resolved"].as_array().unwrap().len(), 1);
    // A ref nobody tracks.
    for args in [
        json!({"op": "definitions", "name": "price", "ref": "nope"}),
        json!({"op": "callers", "name": "price", "ref": "nope", "repo": ["example.test/acme/*"]}),
        json!({"op": "outline", "repo": [APP], "path": "src/main.rs", "ref": "nope"}),
    ] {
        let e = failure(&mut ctx, args.clone());
        assert_eq!(e.code(), "not_found", "{args}");
        assert!(e.to_string().contains("nope"), "{e}");
    }
}

// ---------------------------------------------------------------------------
// paging
// ---------------------------------------------------------------------------

#[test]
fn every_list_pages_to_its_end_and_the_pages_are_the_whole() {
    let f = fixture(false);
    let mut ctx = session(&f);
    let calls = [
        json!({"op": "definitions", "name": "price"}),
        json!({"op": "definitions", "name": "price", "verbosity": "detailed"}),
        json!({"op": "definitions", "name": "Client", "kind": ["struct", "class"]}),
        json!({"op": "references", "name": "Client"}),
        json!({"op": "references", "name": "Client", "verbosity": "detailed"}),
        json!({"op": "references", "name": "price", "repo": ["example.test/acme/*"]}),
        json!({"op": "callers", "name": "audit", "depth": 3}),
        json!({"op": "callers", "name": "audit", "depth": 3, "verbosity": "detailed"}),
        json!({"op": "callers", "name": "Client.round", "depth": 5, "ref": "main"}),
        json!({"op": "callees", "name": "main", "depth": 5}),
        json!({"op": "callees", "name": "main", "depth": 5, "verbosity": "detailed"}),
        json!({"op": "callees", "name": "price", "depth": 2, "path": "**/*.py"}),
        json!({"op": "outline", "repo": [APP], "path": "src/main.rs"}),
    ];
    for args in &calls {
        let mut whole_call = args.clone();
        whole_call["limit"] = json!(200);
        let whole = symbol(&mut ctx, whole_call);
        assert_eq!(whole["more"], false, "{args}");
        let whole = items(&whole);
        assert!(whole.len() >= 2, "{args}: a list worth paging");
        for limit in [1, 2, 3, 200] {
            let (paged, pages) = all_pages(&mut ctx, args, limit);
            assert_eq!(paged, whole, "{args} at limit {limit}");
            assert_eq!(
                pages,
                whole.len().div_ceil(limit as usize),
                "{args} at limit {limit}"
            );
        }
    }

    // The limit and the verbosity may change between pages; the cursor stays good.
    let first = symbol(
        &mut ctx,
        json!({"op": "callees", "name": "main", "depth": 5, "limit": 1}),
    );
    assert_eq!(first["more"], true);
    let rest = symbol(
        &mut ctx,
        json!({"op": "callees", "name": "main", "depth": 5, "limit": 200,
               "verbosity": "detailed", "cursor": first["cursor"]}),
    );
    assert_eq!(rest["more"], false);
    let whole = symbol(
        &mut ctx,
        json!({"op": "callees", "name": "main", "depth": 5, "limit": 200, "verbosity": "detailed"}),
    );
    assert_eq!(
        json!(rest["edges"]),
        json!(whole["edges"].as_array().unwrap()[1..])
    );
    assert_eq!(edges(&first), edges(&whole)[..1]);
}

#[test]
fn a_cursor_belongs_to_its_call_and_expires_with_a_head() {
    let mut f = fixture(false);
    let mut ctx = session(&f);
    let args = json!({"op": "references", "name": "Client", "limit": 2});
    let first = symbol(&mut ctx, args.clone());
    assert_eq!(first["more"], true);
    let cursor = first["cursor"].as_str().unwrap().to_string();

    // Another call: another name, another op, another filter, another ref.
    for other in [
        json!({"op": "references", "name": "price", "cursor": cursor}),
        json!({"op": "callers", "name": "Client", "cursor": cursor}),
        json!({"op": "references", "name": "Client", "path": "src", "cursor": cursor}),
        json!({"op": "references", "name": "Client", "repo": [APP], "cursor": cursor}),
        json!({"op": "references", "name": "Client", "ref": "main", "cursor": cursor}),
        json!({"op": "outline", "repo": [APP], "path": "src/price.rs", "cursor": cursor}),
    ] {
        let e = failure(&mut ctx, other.clone());
        assert_eq!(field_of(&e), "cursor", "{other}");
    }
    // Text that is no cursor at all.
    for text in ["next", "Mg", "eyJ2IjoxfQ"] {
        let e = failure(
            &mut ctx,
            json!({"op": "references", "name": "Client", "cursor": text}),
        );
        assert_eq!(field_of(&e), "cursor", "{text}");
        let e = failure(
            &mut ctx,
            json!({"op": "outline", "repo": [APP], "path": "src/price.rs", "cursor": text}),
        );
        assert_eq!(field_of(&e), "cursor", "{text}");
    }
    let outline = symbol(
        &mut ctx,
        json!({"op": "outline", "repo": [APP], "path": "src/price.rs", "limit": 2}),
    );
    let outline_cursor = outline["cursor"].as_str().unwrap().to_string();

    // Still good for its own call.
    let mut again = args.clone();
    again["cursor"] = json!(cursor);
    let second = symbol(&mut ctx, again.clone());
    assert_eq!(second["more"], false);
    assert_eq!(edges(&second).len(), 2);

    // A push to a repository the call does not read leaves the cursor of a call that
    // names its repository alone: nothing it read moved.
    let lib_args = json!({"op": "definitions", "name": "price", "repo": [LIB], "limit": 1});
    let lib_first = symbol(&mut ctx, lib_args.clone());
    let mut lib_again = lib_args.clone();
    lib_again["cursor"] = lib_first["cursor"].clone();

    f.app
        .write("src/tax.rs", "pub fn tax(c: &crate::price::Client) {}\n");
    f.app.commit("Add tax");
    sync(&f);

    let lib_second = symbol(&mut ctx, lib_again);
    assert_eq!(
        symbols(&lib_second),
        ["lib pricing/core.py:10-11 method Client.price"]
    );
    // The call that read app's head must start again.
    let e = failure(&mut ctx, again);
    assert_eq!(e.code(), "cursor_expired");
    assert_eq!(e.to_json()["error"]["code"], "cursor_expired");
    let e = failure(
        &mut ctx,
        json!({"op": "outline", "repo": [APP], "path": "src/price.rs", "limit": 2,
               "cursor": outline_cursor}),
    );
    assert_eq!(e.code(), "cursor_expired");
    // Made again without the cursor, it answers for the new head.
    let fresh = symbol(
        &mut ctx,
        json!({"op": "references", "name": "Client", "limit": 200}),
    );
    assert_eq!(edges(&fresh).len(), 5);
    assert!(
        edges(&fresh).contains(
            &"app src/tax.rs:1 (tax) -> src/price.rs Client [type import 2 d1]".to_string()
        ),
        "{:#?}",
        edges(&fresh)
    );
    assert_eq!(fresh["edges"][0]["from"]["commit"], f.app.head().to_hex());
}

// ---------------------------------------------------------------------------
// errors
// ---------------------------------------------------------------------------

#[test]
fn arguments_the_tool_refuses() {
    let f = fixture(false);
    let mut ctx = session(&f);
    let cases = [
        // The schema.
        (json!({"name": "price"}), "op"),
        (json!({"op": "implementations", "name": "price"}), "op"),
        (json!({"op": "definitions", "name": ""}), "name"),
        (
            json!({"op": "definitions", "name": "price", "repo": []}),
            "repo",
        ),
        (
            json!({"op": "definitions", "name": "price", "repo": APP}),
            "repo",
        ),
        (
            json!({"op": "definitions", "name": "price", "kind": []}),
            "kind",
        ),
        (
            json!({"op": "definitions", "name": "price", "kind": "method"}),
            "kind",
        ),
        (
            json!({"op": "callers", "name": "price", "depth": 0}),
            "depth",
        ),
        (
            json!({"op": "callers", "name": "price", "depth": 6}),
            "depth",
        ),
        (
            json!({"op": "definitions", "name": "price", "limit": 0}),
            "limit",
        ),
        (
            json!({"op": "definitions", "name": "price", "limit": 201}),
            "limit",
        ),
        (
            json!({"op": "definitions", "name": "price", "verbosity": "full"}),
            "verbosity",
        ),
        (
            json!({"op": "definitions", "name": "price", "as_of": "main"}),
            "as_of",
        ),
        // The rules.
        (json!({"op": "definitions"}), "name"),
        (
            json!({"op": "definitions", "name": "price", "depth": 2}),
            "depth",
        ),
        (
            json!({"op": "references", "name": "price", "depth": 3}),
            "depth",
        ),
        (
            json!({"op": "outline", "repo": [APP], "path": "src/price.rs", "depth": 2}),
            "depth",
        ),
        (json!({"op": "outline", "path": "src/price.rs"}), "repo"),
        (
            json!({"op": "outline", "repo": [APP, LIB], "path": "src/price.rs"}),
            "repo",
        ),
        (
            json!({"op": "outline", "repo": ["example.test/acme/*"], "path": "src/price.rs"}),
            "repo",
        ),
        (json!({"op": "outline", "repo": [APP]}), "path"),
        (
            json!({"op": "outline", "repo": [APP], "path": "src/price.rs", "name": "Client"}),
            "name",
        ),
        // The tool: a kind that is not a symbol kind could never match.
        (
            json!({"op": "definitions", "name": "price", "kind": ["fn"]}),
            "kind",
        ),
        (
            json!({"op": "callers", "name": "price", "kind": ["method", "Method"]}),
            "kind",
        ),
        (
            json!({"op": "outline", "repo": [APP], "path": "src/price.rs", "kind": ["call"]}),
            "kind",
        ),
        // The tool: an outline reads one file.
        (
            json!({"op": "outline", "repo": [APP], "path": "src/*.rs"}),
            "path",
        ),
        (
            json!({"op": "outline", "repo": [APP], "path": "**"}),
            "path",
        ),
        (
            json!({"op": "outline", "repo": [APP], "path": "src"}),
            "path",
        ),
        (
            json!({"op": "outline", "repo": [APP], "path": "src/"}),
            "path",
        ),
        (json!({"op": "outline", "repo": [APP], "path": "/"}), "path"),
        // A name with nothing in it.
        (json!({"op": "definitions", "name": "::"}), "name"),
        (json!({"op": "callers", "name": " . "}), "name"),
    ];
    for (args, field) in cases {
        let e = failure(&mut ctx, args.clone());
        assert_eq!(field_of(&e), field, "{args}: {e}");
    }
    // The message of an unknown kind lists the kinds there are.
    let e = failure(
        &mut ctx,
        json!({"op": "definitions", "name": "price", "kind": ["fn"]}),
    );
    assert!(e.to_string().contains("\"fn\""), "{e}");
    assert!(e.to_string().contains("function, method, class"), "{e}");
    // Nothing was served by any of it.
    assert!(ctx.read_set.tools.is_empty());
    assert!(ctx.read_set.code.is_empty());
}

#[test]
fn what_does_not_exist_is_not_found() {
    let f = fixture(false);
    let mut ctx = session(&f);
    let cases = [
        // A name nobody defines, for every op that takes one, with and without filters.
        json!({"op": "definitions", "name": "nothing"}),
        json!({"op": "references", "name": "nothing"}),
        json!({"op": "callers", "name": "nothing", "depth": 3}),
        json!({"op": "callees", "name": "nothing"}),
        json!({"op": "definitions", "name": "nothing", "path": "src", "kind": ["method"]}),
        json!({"op": "callers", "name": "Other.price"}),
        // Defined, but in no repository that was selected.
        json!({"op": "definitions", "name": "round_up", "repo": [APP, TOOL]}),
        json!({"op": "callers", "name": "audit", "repo": [LIB]}),
        // A repository id that is not configured.
        json!({"op": "definitions", "name": "price", "repo": ["example.test/acme/typo"]}),
        json!({"op": "outline", "repo": ["example.test/acme/typo"], "path": "a.rs"}),
        // Globs that match no repository: the name was looked for nowhere.
        json!({"op": "definitions", "name": "price", "repo": ["nowhere.test/*/*"]}),
        json!({"op": "callees", "name": "price", "repo": ["example.test/acme/x*"]}),
        // A file that is not in the tree.
        json!({"op": "outline", "repo": [APP], "path": "src/nope.rs"}),
        json!({"op": "outline", "repo": [APP], "path": "src/price.rs/x"}),
        json!({"op": "outline", "repo": [LIB], "path": "src/price.rs"}),
    ];
    for args in cases {
        let e = failure(&mut ctx, args.clone());
        assert_eq!(e.code(), "not_found", "{args}: {e}");
        assert_eq!(e.to_json()["error"]["code"], "not_found");
    }
    let e = failure(&mut ctx, json!({"op": "callers", "name": "nothing"}));
    assert_eq!(
        e.to_string(),
        "no symbol named \"nothing\" in the 3 selected repositories"
    );
    assert!(
        ctx.read_set.tools.is_empty(),
        "a failed call is not counted"
    );
}

/// Arguments that pass the schema and mean nothing: each is answered, or refused with
/// one of the contract's codes, and never with `internal`.
#[test]
fn odd_input_is_answered_or_refused_with_a_contract_code() {
    let f = fixture(false);
    let mut ctx = session(&f);
    let long = "a".repeat(20_000);
    let deep = "a.".repeat(5_000);
    let odd = [
        "%",
        "_",
        "*",
        "a'b",
        "a\"b",
        "a\\b",
        "\u{0}",
        "\u{1f4a5}",
        "\n",
        "price\n",
        "..",
        "a..b",
        "->",
        "::price::",
        "price.",
        ".price",
        "Client . price",
        "Client->price",
        "é",
        "\u{202e}",
        "'; DROP TABLE sym; --",
        "?1",
        ":name",
        "price OR 1=1",
        "/",
        "//",
        "\\",
        "-",
        "--",
        long.as_str(),
        deep.as_str(),
    ];
    let mut answered = 0;
    for text in odd {
        let calls = [
            json!({"op": "definitions", "name": text}),
            json!({"op": "references", "name": text, "verbosity": "detailed"}),
            json!({"op": "callers", "name": text, "depth": 5}),
            json!({"op": "callees", "name": text, "path": text}),
            json!({"op": "definitions", "name": "price", "path": text}),
            json!({"op": "definitions", "name": "price", "ref": text}),
            json!({"op": "definitions", "name": "price", "repo": [text]}),
            json!({"op": "definitions", "name": "price", "cursor": text}),
            json!({"op": "outline", "repo": [APP], "path": text, "verbosity": "detailed"}),
            json!({"op": "outline", "repo": [APP], "path": "src/price.rs", "ref": text}),
            json!({"op": "outline", "repo": [text], "path": "src/price.rs"}),
        ];
        for args in calls {
            match call_tool(&mut ctx, "symbol", &args) {
                Ok(value) => {
                    let typed: SymbolResult = serde_json::from_value(value).unwrap();
                    assert!(typed.symbols.is_some() || typed.edges.is_some());
                    answered += 1;
                }
                Err(e) => assert!(e.is_contract_code(), "{args}: {e}"),
            }
        }
    }
    // Some of them do mean something: `price.` and `Client->price` are names, and a
    // path that matches nothing is an empty list.
    assert!(answered > 20, "{answered} answered");
    assert_eq!(
        symbols(&symbol(
            &mut ctx,
            json!({"op": "definitions", "name": "Client->price"})
        )),
        symbols(&symbol(
            &mut ctx,
            json!({"op": "definitions", "name": "Client.price"})
        ))
    );
    assert_eq!(
        symbols(&symbol(
            &mut ctx,
            json!({"op": "definitions", "name": "::price::"})
        )),
        symbols(&symbol(
            &mut ctx,
            json!({"op": "definitions", "name": "price"})
        ))
    );
}

#[test]
fn a_repository_that_is_not_indexed() {
    let f = fixture(true);
    let mut ctx = session(&f);
    // Named outright, it must answer and cannot.
    for args in [
        json!({"op": "definitions", "name": "price", "repo": [ZETA]}),
        json!({"op": "callers", "name": "price", "repo": [APP, ZETA]}),
        json!({"op": "outline", "repo": [ZETA], "path": "pricing/core.py"}),
        // Every repository the glob selects is unindexed: nothing can answer.
        json!({"op": "definitions", "name": "price", "repo": ["example.test/acme/z*"]}),
    ] {
        let e = failure(&mut ctx, args.clone());
        assert_eq!(e.code(), "not_indexed", "{args}: {e}");
    }
    // Brought in by a glob or by the default, it is left out and the rest answer.
    let by_default = symbol(&mut ctx, json!({"op": "definitions", "name": "price"}));
    assert_eq!(symbols(&by_default).len(), 4);
    let by_glob = symbol(
        &mut ctx,
        json!({"op": "callers", "name": "price", "repo": ["example.test/acme/*"], "ref": "main"}),
    );
    assert_eq!(edges(&by_glob).len(), 2);
    // `resolved` shows which repositories those were.
    let answered: Vec<&str> = by_glob["resolved"]
        .as_array()
        .unwrap()
        .iter()
        .map(|r| r["repo"].as_str().unwrap())
        .collect();
    assert_eq!(answered, [APP, LIB]);
    // A name that none of the indexed ones defines may be in the one left out, so the
    // answer is not "no such symbol". Found on a real root during its first sync.
    for args in [
        json!({"op": "definitions", "name": "no_such_name_anywhere"}),
        json!({"op": "callers", "name": "no_such_name_anywhere", "repo": ["example.test/acme/*"]}),
    ] {
        let e = failure(&mut ctx, args.clone());
        assert_eq!(e.code(), "not_indexed", "{args}: {e}");
        assert!(e.to_string().contains(ZETA), "{args}: {e}");
    }
    // Asked of the indexed repositories alone, it is `not_found`.
    let e = failure(
        &mut ctx,
        json!({"op": "definitions", "name": "no_such_name_anywhere", "repo": [APP, LIB, TOOL]}),
    );
    assert_eq!(e.code(), "not_found", "{e}");

    // A root with no index at all.
    drop(ctx);
    std::fs::remove_dir_all(f.t.root.index_dir()).unwrap();
    let mut ctx = session(&f);
    for args in [
        json!({"op": "definitions", "name": "price"}),
        json!({"op": "references", "name": "price", "repo": ["example.test/*/*"]}),
        json!({"op": "outline", "repo": [APP], "path": "src/price.rs"}),
    ] {
        let e = failure(&mut ctx, args.clone());
        assert_eq!(e.code(), "not_indexed", "{args}: {e}");
    }
}

/// A name with more definitions in one repository than a walk starts from.
/// A C call is bound to the prototype in the included header. The walk goes on from
/// the definition behind a prototype, and collects the calls that point at the
/// prototypes of the function it is walking back from.
#[test]
fn a_call_tree_in_c_does_not_end_at_a_header_prototype() {
    let tmp = tempfile::tempdir().unwrap();
    let mut repo = TestRepo::init(tmp.path().join("upstream/parser"));
    repo.write(
        "parse.h",
        "#ifndef PARSE_H\n#define PARSE_H\n\
         int parse(const char *text);\n\
         int parse_with_opts(const char *text, int strict);\n\
         int parse_with_length(const char *text, int length, int strict);\n\
         #endif\n",
    );
    repo.write(
        "parse.c",
        "#include \"parse.h\"\n\n\
         static int new_item(void)\n{\n    return 1;\n}\n\n\
         int parse_with_length(const char *text, int length, int strict)\n{\n    return new_item() + length + strict;\n}\n\n\
         int parse_with_opts(const char *text, int strict)\n{\n    return parse_with_length(text, 0, strict);\n}\n\n\
         int parse(const char *text)\n{\n    return parse_with_opts(text, 0);\n}\n",
    );
    repo.commit("Add a parser with a public header");
    let t = TestRoot::new(tmp.path().join("root"), &[(APP, &repo)]);
    let lease = wait_for_lease(&t.root);
    assert!(
        sync_all(&t.root, &lease, &SyncOptions::default())
            .unwrap()
            .ok()
    );
    drop(lease);
    let mut ctx = testkit::open(t.root.clone(), None, false).unwrap();

    let down = symbol(
        &mut ctx,
        json!({"op": "callees", "name": "parse", "path": "parse.c", "depth": 3}),
    );
    let reached: Vec<(String, u64)> = down["edges"]
        .as_array()
        .unwrap()
        .iter()
        .map(|e| {
            (
                e["to"]["symbol"].as_str().unwrap().to_string(),
                e["depth"].as_u64().unwrap(),
            )
        })
        .collect();
    assert_eq!(
        reached,
        [
            ("parse_with_opts".to_string(), 1),
            ("parse_with_length".to_string(), 2),
            ("new_item".to_string(), 3),
        ],
        "{down:#}"
    );

    let up = symbol(
        &mut ctx,
        json!({"op": "callers", "name": "new_item", "depth": 3}),
    );
    let callers: Vec<(String, String, u64)> = up["edges"]
        .as_array()
        .unwrap()
        .iter()
        .map(|e| {
            (
                e["from"]["symbol"].as_str().unwrap().to_string(),
                e["to"]["symbol"].as_str().unwrap().to_string(),
                e["depth"].as_u64().unwrap(),
            )
        })
        .collect();
    assert_eq!(
        callers,
        [
            ("parse_with_length".to_string(), "new_item".to_string(), 1),
            (
                "parse_with_opts".to_string(),
                "parse_with_length".to_string(),
                2
            ),
            ("parse".to_string(), "parse_with_opts".to_string(), 3),
        ],
        "{up:#}"
    );
}

/// Two calls of one function on one line are one edge: the two would be the same
/// object, field for field.
#[test]
fn two_calls_on_one_line_are_one_edge() {
    let tmp = tempfile::tempdir().unwrap();
    let mut repo = TestRepo::init(tmp.path().join("upstream/twice"));
    repo.write(
        "src/lib.rs",
        "fn one() -> u32 {\n    1\n}\n\nfn other() -> u32 {\n    2\n}\n\n\
         fn twice() -> u32 {\n    one() + other() + one()\n}\n",
    );
    repo.commit("Call one function twice on a line");
    let t = TestRoot::new(tmp.path().join("root"), &[(APP, &repo)]);
    let lease = wait_for_lease(&t.root);
    assert!(
        sync_all(&t.root, &lease, &SyncOptions::default())
            .unwrap()
            .ok()
    );
    drop(lease);
    let mut ctx = testkit::open(t.root.clone(), None, false).unwrap();

    for (op, name) in [("callers", "one"), ("references", "one")] {
        let answer = symbol(&mut ctx, json!({"op": op, "name": name}));
        let list = answer["edges"].as_array().unwrap();
        assert_eq!(list.len(), 1, "{op}: {answer:#}");
        assert_eq!(list[0]["from"]["lines"], json!([10, 10]));
    }
    let answer = symbol(&mut ctx, json!({"op": "callees", "name": "twice"}));
    let to: Vec<&str> = answer["edges"]
        .as_array()
        .unwrap()
        .iter()
        .map(|e| e["to"]["symbol"].as_str().unwrap())
        .collect();
    assert_eq!(to, ["one", "other"], "{answer:#}");
}

#[test]
fn a_name_too_broad_to_walk_is_ambiguous() {
    let tmp = tempfile::tempdir().unwrap();
    let mut repo = TestRepo::init(tmp.path().join("upstream"));
    let count = exograph::syntax::MAX_FRONTIER + 1;
    let mut many = String::new();
    for _ in 0..count {
        many.push_str("def same():\n    pass\n\n");
    }
    many.push_str("def caller():\n    same()\n");
    repo.write("many.py", &many);
    repo.write("few.py", "def few():\n    pass\n\ndef uses():\n    few()\n");
    let head = repo.commit("Add many");
    let t = TestRoot::new(tmp.path().join("root"), &[(APP, &repo)]);
    let lease = t.lease();
    assert!(
        sync_all(&t.root, &lease, &SyncOptions::default())
            .unwrap()
            .ok()
    );
    drop(lease);
    let mut ctx = testkit::open(t.root.clone(), None, false).unwrap();

    for op in ["references", "callers", "callees"] {
        let e = failure(&mut ctx, json!({"op": op, "name": "same"}));
        assert_eq!(e.code(), "ambiguous", "{op}: {e}");
        let body = e.to_json();
        let candidates = body["error"]["candidates"].as_array().unwrap();
        assert_eq!(candidates.len(), 20);
        assert_eq!(
            candidates[0],
            json!({"repo": APP, "path": "many.py", "commit": head.to_hex(),
                   "lines": [1, 2], "symbol": "same"})
        );
        assert_eq!(candidates[19]["lines"], json!([58, 59]));
        assert!(e.to_string().contains("1024"), "{e}");
    }
    // The definitions themselves are listed, a page at a time, to the last one.
    let (all, pages) = all_pages(&mut ctx, &json!({"op": "definitions", "name": "same"}), 200);
    assert_eq!(all.len(), count);
    assert_eq!(pages, count.div_ceil(200));
    let lines: Vec<u64> = all
        .iter()
        .map(|s| s["loc"]["lines"][0].as_u64().unwrap())
        .collect();
    assert!(lines.windows(2).all(|pair| pair[0] < pair[1]));
    assert_eq!(lines[count - 1], 3 * (count as u64 - 1) + 1);
    // A deep page costs more than the first and is still right, detailed too.
    let (detailed, _) = all_pages(
        &mut ctx,
        &json!({"op": "definitions", "name": "same", "verbosity": "detailed"}),
        200,
    );
    assert_eq!(detailed.len(), count);
    assert_eq!(detailed[count - 1]["signature"], "def same()");
    assert_eq!(detailed[count - 1]["loc"], all[count - 1]["loc"]);

    // Narrowed to where the name is not defined, the answer is an empty list: the name
    // exists, the filter matched nothing. Other names were never affected.
    let narrowed = symbol(
        &mut ctx,
        json!({"op": "callers", "name": "same", "path": "few.py"}),
    );
    assert_eq!(narrowed["edges"], json!([]));
    let few = symbol(&mut ctx, json!({"op": "callers", "name": "few"}));
    assert_eq!(
        edges(&few),
        ["app few.py:5 (uses) -> few.py few [call unique-name 3 d1]"]
    );
}

/// A list of more than a thousand edges, from a hop wider than a walk starts from: the
/// same at any page size, and whole.
#[test]
fn a_long_list_pages_the_same_at_any_limit() {
    let tmp = tempfile::tempdir().unwrap();
    let mut repo = TestRepo::init(tmp.path().join("upstream"));
    let count = exograph::syntax::MAX_FRONTIER + 6;
    let mut wide = String::from("def leaf():\n    pass\n\n");
    for i in 0..count {
        wide.push_str(&format!("def f{i:04}():\n    leaf()\n\n"));
    }
    wide.push_str("def first_user():\n    f0000()\n\n");
    wide.push_str(&format!("def last_user():\n    f{:04}()\n", count - 1));
    repo.write("wide.py", &wide);
    repo.commit("Add wide");
    let t = TestRoot::new(tmp.path().join("root"), &[(APP, &repo)]);
    let lease = t.lease();
    assert!(
        sync_all(&t.root, &lease, &SyncOptions::default())
            .unwrap()
            .ok()
    );
    drop(lease);
    let mut ctx = testkit::open(t.root.clone(), None, false).unwrap();

    // One hop: every caller of `leaf`, in line order, whatever the page size.
    let one_hop = json!({"op": "callers", "name": "leaf"});
    let (by_200, pages) = all_pages(&mut ctx, &one_hop, 200);
    assert_eq!(by_200.len(), count);
    assert_eq!(pages, count.div_ceil(200));
    let lines: Vec<u64> = by_200
        .iter()
        .map(|e| e["from"]["lines"][0].as_u64().unwrap())
        .collect();
    let expected: Vec<u64> = (0..count as u64).map(|i| 5 + 3 * i).collect();
    assert_eq!(lines, expected);
    let (by_97, _) = all_pages(&mut ctx, &one_hop, 97);
    assert_eq!(by_97, by_200);
    // Detailed pages are the same edges, each with its own line.
    let mut detailed_call = one_hop.clone();
    detailed_call["verbosity"] = json!("detailed");
    let (detailed, _) = all_pages(&mut ctx, &detailed_call, 150);
    assert_eq!(detailed.len(), count);
    for (with_text, without) in detailed.iter().zip(&by_200) {
        assert_eq!(with_text["text"], "    leaf()");
        assert_eq!(with_text["from"], without["from"]);
        assert_eq!(with_text["to"], without["to"]);
    }

    // Two hops: the first hop is the same list, and the second follows it.
    let two_hops = json!({"op": "callers", "name": "leaf", "depth": 2});
    let (deep, _) = all_pages(&mut ctx, &two_hops, 200);
    assert_eq!(deep[..count], by_200[..]);
    // The second hop goes on from every caller the first one found, the last as well
    // as the first, although there are more of them than a walk starts from.
    assert_eq!(
        edges(&json!({"edges": deep[count..]})),
        [
            format!(
                "app wide.py:{} (first_user) -> wide.py f0000 [call unique-name 3 d2]",
                5 + 3 * count
            ),
            format!(
                "app wide.py:{} (last_user) -> wide.py f{:04} [call unique-name 3 d2]",
                8 + 3 * count,
                count - 1
            ),
        ]
    );
    let (deep_by_97, _) = all_pages(&mut ctx, &two_hops, 97);
    assert_eq!(deep_by_97, deep);

    // With every edge relabelled tier 1, each list is complete on its last page and
    // on no page before it.
    let conn = rusqlite::Connection::open(t.root.shard_path(APP)).unwrap();
    conn.execute("UPDATE edge SET resolver = 'scip', tier = 1", [])
        .unwrap();
    drop(conn);
    let flags = |ctx: &mut Ctx, args: &Value| -> Vec<bool> {
        page_answers(ctx, args, 200)
            .iter()
            .map(|answer| answer["exhaustive"] == json!(true))
            .collect()
    };
    assert_eq!(
        flags(&mut ctx, &one_hop),
        [false, false, false, false, false, true]
    );
    assert_eq!(
        flags(&mut ctx, &two_hops),
        [false, false, false, false, false, true]
    );
    assert_eq!(
        flags(
            &mut ctx,
            &json!({"op": "callers", "name": "f0000", "depth": 2})
        ),
        [true]
    );
}

// ---------------------------------------------------------------------------
// exhaustive
// ---------------------------------------------------------------------------

/// No resolver of this build is tier 1, so the test relabels the edges of the indexed
/// shards itself to see `exhaustive` turn true.
#[test]
fn exhaustive_only_when_the_whole_list_is_tier_one() {
    let f = fixture(true);
    let mut ctx = session(&f);
    let relabel = |repo: &str, sql: &str| {
        let conn = rusqlite::Connection::open(f.t.root.shard_path(repo)).unwrap();
        conn.execute(sql, []).unwrap();
    };
    let exhaustive = |ctx: &mut Ctx, args: Value| symbol(ctx, args)["exhaustive"] == json!(true);
    let callers = json!({"op": "callers", "name": "audit", "repo": [APP, TOOL], "depth": 2});

    assert!(!exhaustive(&mut ctx, callers.clone()));
    relabel(APP, "UPDATE edge SET resolver = 'scip', tier = 1");
    // One repository's edges are compiler-accurate and the other's are not.
    assert!(!exhaustive(&mut ctx, callers.clone()));
    relabel(TOOL, "UPDATE edge SET resolver = 'scip', tier = 1");
    let whole = symbol(&mut ctx, callers.clone());
    assert_eq!(whole["exhaustive"], true);
    assert_eq!(whole["edges"].as_array().unwrap().len(), 4);
    assert_eq!(whole["edges"][0]["resolver"], "scip");
    assert_eq!(whole["edges"][0]["tier"], 1);

    // Only the last page can say so: before it, the rest has not been looked at.
    let mut paged = callers.clone();
    paged["limit"] = json!(3);
    let first = symbol(&mut ctx, paged.clone());
    assert_eq!(
        (&first["more"], &first["exhaustive"]),
        (&json!(true), &json!(false))
    );
    paged["cursor"] = first["cursor"].clone();
    let last = symbol(&mut ctx, paged);
    assert_eq!(
        (&last["more"], &last["exhaustive"]),
        (&json!(false), &json!(true))
    );

    // An empty list proves nothing, and symbols have no tier.
    assert!(!exhaustive(
        &mut ctx,
        json!({"op": "callers", "name": "main", "repo": [APP]})
    ));
    assert!(!exhaustive(
        &mut ctx,
        json!({"op": "definitions", "name": "audit", "repo": [APP, TOOL]})
    ));
    assert!(!exhaustive(
        &mut ctx,
        json!({"op": "outline", "repo": [APP], "path": "src/main.rs"})
    ));
    // A selected repository that could not answer: more may exist there.
    assert!(!exhaustive(
        &mut ctx,
        json!({"op": "callers", "name": "audit", "depth": 2})
    ));
    assert!(!exhaustive(
        &mut ctx,
        json!({"op": "callers", "name": "audit", "repo": ["example.test/*/*"], "depth": 2})
    ));
    // One edge above tier 1 anywhere in the list.
    relabel(
        TOOL,
        "UPDATE edge SET resolver = 'fuzzy', tier = 4 WHERE src_ref = (SELECT max(src_ref) FROM edge)",
    );
    assert!(!exhaustive(&mut ctx, callers));
}

// ---------------------------------------------------------------------------
// the read-set, and the rebuilt index
// ---------------------------------------------------------------------------

#[test]
fn the_read_set_holds_every_location_served() {
    let f = fixture(false);
    let mut ctx = session(&f);
    let (app, tool) = (f.app_main.to_hex(), f.tool_head.to_hex());

    symbol(
        &mut ctx,
        json!({"op": "definitions", "name": "Client", "repo": [APP]}),
    );
    assert_eq!(
        ctx.read_set.code,
        [format!("code://{APP}/src/price.rs#Client@{app}")]
    );
    // Both ends of every edge: the far end by its symbol, the near end by the symbol
    // around the reference, or by its line when it is in none.
    symbol(
        &mut ctx,
        json!({"op": "callers", "name": "audit", "depth": 2}),
    );
    assert_eq!(
        ctx.read_set.code,
        [
            format!("code://{APP}/src/price.rs#Client@{app}"),
            format!("code://{APP}/src/main.rs#audit@{app}"),
            format!("code://{APP}/src/main.rs#main@{app}"),
            format!("code://{APP}/src/main.rs#report@{app}"),
            format!("code://{TOOL}/main.js#L7@{tool}"),
            format!("code://{TOOL}/main.js#audit@{tool}"),
            format!("code://{TOOL}/main.js#main@{tool}"),
        ]
    );
    // An outline at another ref is another commit; what was served before is not
    // recorded twice.
    symbol(
        &mut ctx,
        json!({"op": "outline", "repo": [APP], "path": "src/main.rs", "ref": "release", "limit": 1}),
    );
    symbol(&mut ctx, json!({"op": "callers", "name": "audit"}));
    assert_eq!(ctx.read_set.code.len(), 8);
    assert_eq!(
        ctx.read_set.code[7],
        format!("code://{APP}/src/main.rs#price@{}", f.app_release.to_hex())
    );
    // Only what was on the page was served: the outline's second symbol was not.
    assert!(!ctx.read_set.code.contains(&format!(
        "code://{APP}/src/main.rs#main@{}",
        f.app_release.to_hex()
    )));
    assert!(
        ctx.read_set.commits.is_empty(),
        "a resolved entry is not a location"
    );
    assert!(ctx.read_set.notes.is_empty());
    assert_eq!(ctx.read_set.tools.get("symbol"), Some(&4));
    // A call that fails serves nothing.
    failure(&mut ctx, json!({"op": "callers", "name": "nothing"}));
    assert_eq!(ctx.read_set.tools.get("symbol"), Some(&4));
    assert_eq!(ctx.read_set.code.len(), 8);
}

/// Every kind of call, answers and errors alike, as the text a client would receive.
fn answers(ctx: &mut Ctx) -> Vec<(String, String)> {
    let mut calls = Vec::new();
    for verbosity in ["concise", "detailed"] {
        for (op, name) in [
            ("definitions", "price"),
            ("definitions", "Client"),
            ("definitions", "main"),
            ("references", "Client"),
            ("references", "price"),
            ("callers", "audit"),
            ("callers", "Client.round"),
            ("callees", "main"),
            ("callees", "price"),
            ("callers", "nothing"),
        ] {
            for depth in [1, 3] {
                if depth > 1 && !op.starts_with("call") {
                    continue;
                }
                calls.push(json!({"op": op, "name": name, "depth": depth, "verbosity": verbosity}));
                calls.push(
                    json!({"op": op, "name": name, "depth": depth, "verbosity": verbosity,
                                  "limit": 1}),
                );
                calls.push(
                    json!({"op": op, "name": name, "depth": depth, "verbosity": verbosity,
                                  "ref": "release"}),
                );
                calls.push(
                    json!({"op": op, "name": name, "depth": depth, "verbosity": verbosity,
                                  "repo": ["example.test/acme/*"], "kind": ["method", "function"]}),
                );
            }
        }
        for path in ["src/main.rs", "src/price.rs", "README.md", "src/nope.rs"] {
            calls.push(
                json!({"op": "outline", "repo": [APP], "path": path, "verbosity": verbosity}),
            );
            calls.push(
                json!({"op": "outline", "repo": [APP], "path": path, "verbosity": verbosity,
                              "ref": "release", "limit": 2}),
            );
        }
        calls.push(
            json!({"op": "outline", "repo": [LIB], "path": "pricing/core.py",
                          "verbosity": verbosity}),
        );
        calls.push(
            json!({"op": "outline", "repo": [TOOL], "path": "main.js", "verbosity": verbosity}),
        );
    }
    let mut out = Vec::new();
    for args in calls {
        // Each call, and every page after its first.
        let mut next = args.clone();
        loop {
            let text = match call_tool(ctx, "symbol", &next) {
                Ok(value) => serde_json::to_string(&value).unwrap(),
                Err(e) => serde_json::to_string(&e.to_json()).unwrap(),
            };
            let value: Value = serde_json::from_str(&text).unwrap();
            out.push((next.to_string(), text));
            match value.get("cursor").and_then(Value::as_str) {
                Some(cursor) => {
                    next = args.clone();
                    next["cursor"] = json!(cursor);
                }
                None => break,
            }
        }
    }
    out
}

#[test]
fn a_rebuilt_index_gives_the_same_bytes() {
    let f = fixture(false);
    let mut ctx = session(&f);
    let before = answers(&mut ctx);
    assert!(before.len() > 150, "{} calls", before.len());
    let answered = before
        .iter()
        .filter(|(_, text)| !text.starts_with("{\"error\""))
        .count();
    assert!(answered > 100, "{answered} calls were answered");
    // Asked again, the same session gives the same bytes.
    assert_eq!(answers(&mut ctx), before);

    // `rm -rf index/`, then a sync from the mirrors alone.
    std::fs::remove_dir_all(f.t.root.index_dir()).unwrap();
    let e = failure(&mut ctx, json!({"op": "definitions", "name": "price"}));
    assert_eq!(e.code(), "not_indexed");
    let lease = wait_for_lease(&f.t.root);
    let options = SyncOptions {
        fetch: false,
        repo: None,
    };
    assert!(sync_all(&f.t.root, &lease, &options).unwrap().ok());
    drop(lease);

    // The session that was open across the rebuild, and a new one.
    let after = answers(&mut ctx);
    for (old, new) in before.iter().zip(&after) {
        assert_eq!(old, new);
    }
    assert_eq!(after.len(), before.len());
    let mut fresh = session(&f);
    assert_eq!(answers(&mut fresh), before);
}

// ---------------------------------------------------------------------------
// measurement
// ---------------------------------------------------------------------------

/// p50 and p95 of a list of durations, in milliseconds.
fn percentiles(mut times: Vec<std::time::Duration>) -> (f64, f64) {
    times.sort_unstable();
    let at = |q: f64| {
        let i = ((times.len() as f64 - 1.0) * q).round() as usize;
        times[i].as_secs_f64() * 1000.0
    };
    (at(0.5), at(0.95))
}

/// The tool over a root that already exists, such as one that mirrors a public
/// repository. A measurement and a crash check, not a test of answers: every call must
/// be answered, or refused with a contract code, and the timings are printed.
///
/// ```text
/// exograph sync --root <dir>
/// EXOGRAPH_REAL_ROOT=<dir> cargo test --release --test tool_symbol -- --ignored --nocapture
/// ```
#[test]
#[ignore = "needs EXOGRAPH_REAL_ROOT, a synced root"]
fn measure_on_a_real_root() {
    use std::time::{Duration, Instant};

    let dir = std::env::var("EXOGRAPH_REAL_ROOT").expect("EXOGRAPH_REAL_ROOT names a synced root");
    let root = exograph::store::Root::open(&dir).unwrap();
    let mut ctx = Ctx::open_as(root.clone(), None, false).unwrap();
    for repo in &root.config.repos {
        let (names, paths): (Vec<String>, Vec<String>) = {
            let view = exograph::store::RepoView::open(&root, &repo.id).unwrap();
            let head = view.default_head();
            println!("== {} at {}", repo.id, head.commit);
            let list = |sql: &str| -> Vec<String> {
                view.conn
                    .prepare(sql)
                    .unwrap()
                    .query_map([head.ref_id], |r| r.get(0))
                    .unwrap()
                    .collect::<rusqlite::Result<_>>()
                    .unwrap()
            };
            (
                // The 30 most referenced symbol names.
                list(
                    "SELECT y.name FROM edge e JOIN tree d ON d.id = e.dst_tree
                     JOIN sym y ON y.blob_id = d.blob_id AND y.local_id = e.dst_sym
                     WHERE e.ref_id = ?1 GROUP BY y.name ORDER BY count(*) DESC, y.name LIMIT 30",
                ),
                list("SELECT path FROM tree WHERE ref_id = ?1 ORDER BY path"),
            )
        };

        for (label, limit, verbosity) in [
            ("limit 20, concise", 20, "concise"),
            ("limit 200, detailed", 200, "detailed"),
        ] {
            for (op, depth) in [
                ("definitions", 1),
                ("references", 1),
                ("callers", 2),
                ("callees", 2),
                ("callers", 5),
                ("callees", 5),
            ] {
                let mut times: Vec<Duration> = Vec::new();
                let (mut served, mut refused) = (0usize, 0usize);
                for name in &names {
                    let args = json!({"op": op, "name": name, "repo": [repo.id], "depth": depth,
                                      "limit": limit, "verbosity": verbosity});
                    let start = Instant::now();
                    let answer = call_tool(&mut ctx, "symbol", &args);
                    times.push(start.elapsed());
                    match answer {
                        Ok(value) => served += items(&value).len(),
                        Err(e) => {
                            assert!(e.is_contract_code(), "{args}: {e}");
                            refused += 1;
                        }
                    }
                }
                if times.is_empty() {
                    continue;
                }
                let (p50, p95) = percentiles(times);
                println!(
                    "symbol {op} depth {depth}, {label}: {} names, {served} items, {refused} refused, p50 {p50:.2} ms, p95 {p95:.2} ms",
                    names.len()
                );
            }
        }

        // Every file's outline.
        for verbosity in ["concise", "detailed"] {
            let start = Instant::now();
            let mut listed = 0;
            for path in &paths {
                let args = json!({"op": "outline", "repo": [repo.id], "path": path,
                                  "limit": 200, "verbosity": verbosity});
                match call_tool(&mut ctx, "symbol", &args) {
                    Ok(value) => listed += items(&value).len(),
                    // A path with a `*` in it cannot be asked for.
                    Err(e) => assert!(e.is_contract_code(), "{args}: {e}"),
                }
            }
            println!(
                "symbol outline of {} files, first 200 symbols each, {verbosity}: {listed} symbols, {:.1} ms",
                paths.len(),
                start.elapsed().as_secs_f64() * 1000.0
            );
        }

        // Paging deep: every page of the references to the most referenced name.
        if let Some(name) = names.first() {
            let args = json!({"op": "references", "name": name, "repo": [repo.id],
                              "verbosity": "detailed"});
            let mut cursor: Option<String> = None;
            let mut pages: Vec<Duration> = Vec::new();
            let mut total = 0;
            loop {
                let mut call = args.clone();
                call["limit"] = json!(200);
                if let Some(cursor) = &cursor {
                    call["cursor"] = json!(cursor);
                }
                let start = Instant::now();
                let answer = match call_tool(&mut ctx, "symbol", &call) {
                    Ok(answer) => answer,
                    Err(e) => {
                        assert!(e.is_contract_code(), "{call}: {e}");
                        break;
                    }
                };
                pages.push(start.elapsed());
                total += items(&answer).len();
                match answer.get("cursor").and_then(Value::as_str) {
                    Some(next) if pages.len() < 200 => cursor = Some(next.to_string()),
                    _ => break,
                }
            }
            if let (Some(first), Some(last)) = (pages.first(), pages.last()) {
                println!(
                    "symbol references of {name:?}, every page of 200, detailed: {total} edges in {} pages, first page {:.2} ms, last page {:.2} ms",
                    pages.len(),
                    first.as_secs_f64() * 1000.0,
                    last.as_secs_f64() * 1000.0
                );
            }
        }
    }
}
