//! The `history` tool through `mcp::call_tool`, on roots built from scripted
//! repositories and indexed by the whole pipeline (`sync_all`): every `op` and
//! parameter, both verbosity levels, paging to exhaustion, every error code the tool
//! answers with, the order of each list, the `resolved` entries, and that the answers
//! are byte for byte the same after `rm -rf index/` and a new sync.

use exograph::Error;
use exograph::git::testkit::TestRepo;
use exograph::history::SCAN_MAX_CHANGES;
use exograph::mcp::types::HistoryResult;
use exograph::mcp::{Ctx, call_tool, readset};
use exograph::store::testkit::{self, AGENT, CONFIG_HEAD, TestRoot};
use exograph::store::{SyncOptions, sync_all};
use exograph::util::{Oid, parse_rfc3339};
use serde_json::{Value, json};

const PAYMENTS: &str = "example.test/acme/payments";
const WEB: &str = "example.test/acme/web";
const MAIN: &str = "refs/heads/main";

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

fn at(time: &str) -> i64 {
    parse_rfc3339(time).unwrap_or_else(|| panic!("{time} is not a time"))
}

fn sync(t: &TestRoot) {
    let lease = t.lease();
    let report = sync_all(&t.root, &lease, &SyncOptions::default()).unwrap();
    assert!(report.ok(), "{report:#?}");
}

/// A session that reads the index and does not hold the lease, for the agent of the
/// test roots acting for their person.
fn session(t: &TestRoot) -> Ctx {
    testkit::open(t.root.clone(), Some(AGENT.to_string()), false).unwrap()
}

/// A call that must succeed. Every answer is also checked against the contract's
/// shape: it reads into [`HistoryResult`] and writes out as the same JSON, and it has a
/// cursor exactly when it says there is more.
fn ok(ctx: &mut Ctx, args: Value) -> Value {
    let value = call_tool(ctx, "history", &args).unwrap_or_else(|e| panic!("{args}: {e}"));
    let typed: HistoryResult =
        serde_json::from_value(value.clone()).unwrap_or_else(|e| panic!("{args}: {e}\n{value}"));
    assert_eq!(serde_json::to_value(&typed).unwrap(), value, "{args}");
    assert_eq!(
        value.get("cursor").is_some(),
        value["more"] == json!(true),
        "{args}: {value}"
    );
    value
}

fn err(ctx: &mut Ctx, args: Value) -> Error {
    match call_tool(ctx, "history", &args) {
        Ok(value) => panic!("{args} should fail, and answered {value}"),
        Err(e) => e,
    }
}

/// The `field` of an `invalid_argument`.
fn field(ctx: &mut Ctx, args: Value) -> String {
    let e = err(ctx, args.clone());
    assert_eq!(e.code(), "invalid_argument", "{args}: {e}");
    e.to_json()["error"]["field"].as_str().unwrap().to_string()
}

fn code(ctx: &mut Ctx, args: Value) -> &'static str {
    err(ctx, args).code()
}

fn hex(oid: &Oid) -> String {
    oid.to_hex()
}

fn hexes(oids: &[Oid]) -> Vec<String> {
    oids.iter().map(Oid::to_hex).collect()
}

/// The commit ids of a `commits` list, in the order served.
fn served(value: &Value) -> Vec<String> {
    value["commits"]
        .as_array()
        .unwrap_or_else(|| panic!("no commits in {value}"))
        .iter()
        .map(|c| c["loc"]["commit"].as_str().unwrap().to_string())
        .collect()
}

/// `args` with more keys.
fn with(args: &Value, more: Value) -> Value {
    let mut out = args.clone();
    for (key, value) in more.as_object().unwrap() {
        out[key] = value.clone();
    }
    out
}

/// Follows a call's cursors to the end. Returns every page.
fn pages(ctx: &mut Ctx, args: &Value) -> Vec<Value> {
    let mut out = vec![ok(ctx, args.clone())];
    while out.last().unwrap()["more"] == json!(true) {
        let cursor = out.last().unwrap()["cursor"].clone();
        out.push(ok(ctx, with(args, json!({ "cursor": cursor }))));
        assert!(out.len() < 100, "paging does not end: {args}");
    }
    out
}

fn resolved(input: &str, as_: &str, repo: &str, commit: &Oid, time: &str) -> Value {
    json!({ "input": input, "as": as_, "repo": repo, "ref": MAIN,
            "commit": hex(commit), "commit_time": time })
}

// ---------------------------------------------------------------------------
// The fixture
// ---------------------------------------------------------------------------

const PRICE_V0: &str = "pub fn price() -> u32 {\n    1\n}\n\npub fn tax() -> u32 {\n    2\n}\n";
const PRICE_V1: &str = "pub fn price() -> u32 {\n    10\n}\n\npub fn tax() -> u32 {\n    2\n}\n";
const PRICE_V2: &str = "pub fn price() -> u32 {\n    10\n}\n\npub fn tax() -> u32 {\n    3\n}\n";

/// Two repositories.
///
/// ```text
/// payments   p0 -- p1 -- p2 -- p3 -- m -- p4      main (the indexed ref)
///                          \        /       \
///                           f1 -- f2         side  (a branch nothing tracks)
/// web        w0 -- w1 -- w2
/// ```
///
/// | Commit | Time (2024) | Author | Changes | Attribution |
/// |---|---|---|---|---|
/// | p0 | 01-05 | Ada | `.mailmap`, `README.md`, `src/price.rs` | none |
/// | p1 | 01-20 | Grace, under an old address | `price()` in `src/price.rs` | none |
/// | p2 | 02-03 | Ada | adds `src/round.rs`, with the marker | `Assisted-by: codex:openai/gpt-5` |
/// | f1 | 02-10 | Grace | adds `src/discount.rs` | none |
/// | f2 | 02-11 | Ada | `src/discount.rs` | `Co-Authored-By: Claude` |
/// | p3 | 02-12 | Ada | `tax()` in `src/price.rs` | a human co-author |
/// | m | 02-15 | Ada | merges f1 and f2 | none |
/// | p4 | 03-01 | Ada | removes the marker from `src/round.rs` | none |
/// | w0 | 01-10 | Ada | adds `index.html` | none |
/// | w1 | 02-20 | Ada | `index.html` with the marker, `src/app.js` | `Assisted-by: codex:openai/gpt-5` |
/// | w2 | 03-05 | Grace | a second line in `index.html` | none |
struct Rich {
    _tmp: tempfile::TempDir,
    payments: TestRepo,
    web: TestRepo,
    t: TestRoot,
    p: [Oid; 5],
    f: [Oid; 2],
    m: Oid,
    side: Oid,
    w: [Oid; 3],
}

const MARKER: &str = "ROUNDING_MARKER";

fn rich() -> Rich {
    rich_tracking(&["HEAD"])
}

/// [`rich`] with the tracked refs of payments given. Web tracks `HEAD`.
fn rich_tracking(payments_refs: &[&str]) -> Rich {
    let tmp = tempfile::tempdir().unwrap();
    let mut payments = TestRepo::init(tmp.path().join("upstream/payments"));
    payments.write(
        ".mailmap",
        "Grace Fixture <grace@example.test> <grace.old@example.test>\n",
    );
    payments.write("README.md", "payments\n");
    payments.write("src/price.rs", PRICE_V0);
    payments.set_time(at("2024-01-05T10:00:00Z"));
    let p0 = payments.commit("Add price and tax");

    payments.write("src/price.rs", PRICE_V1);
    payments.set_time(at("2024-01-20T10:00:00Z"));
    let p1 = payments.commit_as("Raise the price", "Grace Old", "grace.old@example.test");

    payments.write(
        "src/round.rs",
        format!("pub fn round_up(x: u32) -> u32 {{\n    x + 1 // {MARKER}\n}}\n"),
    );
    payments.set_time(at("2024-02-03T10:00:00Z"));
    let p2 = payments
        .commit("Add rounding\n\nThe body of the message.\n\nAssisted-by: codex:openai/gpt-5");

    payments.branch("feature").checkout("feature");
    payments.write("src/discount.rs", "pub fn discount() -> u32 {\n    5\n}\n");
    payments.set_time(at("2024-02-10T10:00:00Z"));
    let f1 = payments.commit_as("Add discount", "Grace Fixture", "grace@example.test");
    payments.write("src/discount.rs", "pub fn discount() -> u32 {\n    7\n}\n");
    payments.set_time(at("2024-02-11T10:00:00Z"));
    let f2 = payments.commit("Tune discount\n\nCo-Authored-By: Claude <noreply@anthropic.com>");

    payments.checkout("main");
    payments.write("src/price.rs", PRICE_V2);
    payments.set_time(at("2024-02-12T10:00:00Z"));
    let p3 = payments.commit("Change tax\n\nCo-authored-by: Grace Fixture <grace@example.test>");
    payments.set_time(at("2024-02-15T10:00:00Z"));
    let m = payments.merge("feature", "Merge feature");
    payments.write(
        "src/round.rs",
        "pub fn round_up(x: u32) -> u32 {\n    x + 2\n}\n",
    );
    payments.set_time(at("2024-03-01T10:00:00Z"));
    let p4 = payments.commit("Drop the rounding marker");

    payments.branch("side").checkout("side");
    payments.write("side.txt", "not merged\n");
    payments.set_time(at("2024-03-02T10:00:00Z"));
    let side = payments.commit("Not merged");
    payments.checkout("main");

    let mut web = TestRepo::init(tmp.path().join("upstream/web"));
    web.write("index.html", "<p>hello</p>\n");
    web.set_time(at("2024-01-10T10:00:00Z"));
    let w0 = web.commit("Add the page");
    web.write("index.html", format!("<p>hello {MARKER}</p>\n"));
    web.write("src/app.js", "function greet() {\n  return 1;\n}\n");
    web.set_time(at("2024-02-20T10:00:00Z"));
    let w1 = web.commit("Greet\n\nAssisted-by: codex:openai/gpt-5");
    web.write("index.html", format!("<p>hello {MARKER}</p>\n<p>bye</p>\n"));
    web.set_time(at("2024-03-05T10:00:00Z"));
    let w2 = web.commit_as("Polish", "Grace Fixture", "grace@example.test");

    let config = format!(
        "{CONFIG_HEAD}\
         \n[[repo]]\nurl = {:?}\nid = {PAYMENTS:?}\nrefs = {payments_refs:?}\n\
         \n[[repo]]\nurl = {:?}\nid = {WEB:?}\nrefs = [\"HEAD\"]\n",
        payments.url(),
        web.url(),
    );
    let t = TestRoot::with_config(tmp.path().join("root"), &config);
    sync(&t);
    Rich {
        _tmp: tmp,
        payments,
        web,
        t,
        p: [p0, p1, p2, p3, p4],
        f: [f1, f2],
        m,
        side,
        w: [w0, w1, w2],
    }
}

impl Rich {
    /// The first-parent chain of payments, head first.
    fn chain(&self) -> Vec<String> {
        let p = &self.p;
        hexes(&[p[4], self.m, p[3], p[2], p[1], p[0]])
    }

    /// Every non-merge commit of payments, newest first.
    fn all(&self) -> Vec<String> {
        let p = &self.p;
        hexes(&[p[4], p[3], self.f[1], self.f[0], p[2], p[1], p[0]])
    }

    /// The chain of web, head first.
    fn web_chain(&self) -> Vec<String> {
        hexes(&[self.w[2], self.w[1], self.w[0]])
    }
}

// ---------------------------------------------------------------------------
// The owner's question
// ---------------------------------------------------------------------------

/// "What changed under this path last quarter" is one call (KICKOFF.md, History stage).
#[test]
fn what_changed_under_a_path_last_quarter_is_one_call() {
    let tmp = tempfile::tempdir().unwrap();
    let mut repo = TestRepo::init(tmp.path().join("upstream"));
    let mut commit = |time: &str, message: &str, path: &str, content: &str| {
        repo.write(path, content);
        repo.set_time(at(time));
        repo.commit(message)
    };
    let invoice = "src/billing/invoice.rs";
    commit(
        "2026-05-10T09:00:00Z",
        "Add invoices",
        invoice,
        "fn invoice() {}\n",
    );
    let before = commit(
        "2026-06-30T23:59:59Z",
        "The last second of the second quarter",
        invoice,
        "fn invoice() { 1 }\n",
    );
    let first = commit(
        "2026-07-01T00:00:00Z",
        "The first second of the third quarter",
        invoice,
        "fn invoice() { 2 }\n",
    );
    commit(
        "2026-08-15T12:00:00Z",
        "Elsewhere in the quarter",
        "docs/guide.md",
        "guide\n",
    );
    let last = commit(
        "2026-09-30T23:59:59Z",
        "The last second of the third quarter",
        "src/billing/tax.rs",
        "fn tax() {}\n",
    );
    commit(
        "2026-10-01T00:00:00Z",
        "The first second of the fourth quarter",
        invoice,
        "fn invoice() { 3 }\n",
    );
    let t = TestRoot::new(tmp.path().join("root"), &[(PAYMENTS, &repo)]);
    sync(&t);
    let mut ctx = session(&t);

    let quarter = json!({
        "op": "log", "repo": [PAYMENTS], "path": "src/billing",
        "since": "2026-07-01", "until": "2026-09-30"
    });
    let answer = ok(&mut ctx, quarter.clone());
    assert_eq!(
        answer,
        json!({
            "resolved": [
                resolved("2026-07-01", "date", PAYMENTS, &before, "2026-06-30T23:59:59Z"),
                resolved("2026-09-30", "date", PAYMENTS, &last, "2026-09-30T23:59:59Z"),
            ],
            "more": false,
            "commits": [
                { "loc": { "repo": PAYMENTS, "commit": hex(&last) },
                  "time": "2026-09-30T23:59:59Z",
                  "subject": "The last second of the third quarter" },
                { "loc": { "repo": PAYMENTS, "commit": hex(&first) },
                  "time": "2026-07-01T00:00:00Z",
                  "subject": "The first second of the third quarter" },
            ]
        }),
        "both named days are in, the days around them are out, and so is the commit \
         that changed another path"
    );

    // The same question with the files named: one call at detailed.
    let detailed = ok(&mut ctx, with(&quarter, json!({ "verbosity": "detailed" })));
    assert_eq!(
        detailed["commits"][0]["files"],
        json!([{ "path": "src/billing/tax.rs", "status": "A", "added": 1, "deleted": 0 }])
    );
    assert_eq!(
        detailed["commits"][1]["files"],
        json!([{ "path": invoice, "status": "M", "added": 1, "deleted": 1 }])
    );

    // And as counts per file.
    let counts = ok(
        &mut ctx,
        with(&quarter, json!({ "op": "activity", "group_by": "path" })),
    );
    assert_eq!(counts["resolved"], answer["resolved"]);
    assert_eq!(
        counts["groups"],
        json!([
            { "key": format!("{PAYMENTS}/{invoice}"), "commits": 1, "added": 1, "deleted": 1, "authors": 1 },
            { "key": format!("{PAYMENTS}/src/billing/tax.rs"), "commits": 1, "added": 1, "deleted": 0, "authors": 1 },
        ])
    );

    // Exact times work as bounds too: `since` is exclusive, `until` inclusive.
    let exact = ok(
        &mut ctx,
        json!({ "op": "log", "repo": [PAYMENTS],
                "since": "2026-07-01T00:00:00Z", "until": "2026-08-15T12:00:00Z" }),
    );
    assert_eq!(exact["commits"].as_array().unwrap().len(), 2);
    assert_eq!(exact["resolved"][0]["commit"], hex(&before));
    assert_eq!(exact["commits"][1]["loc"]["commit"], hex(&first));
}

// ---------------------------------------------------------------------------
// log
// ---------------------------------------------------------------------------

/// Off the first-parent chain a path keeps the merges `git log -- <path>` shows: those
/// whose path differs from every parent. A merge that took the path as one parent had
/// it (TREESAME to that parent) stays out, and `pickaxe` lists no merge.
#[test]
fn log_by_path_keeps_a_merge_that_differs_from_every_parent() {
    let tmp = tempfile::tempdir().unwrap();
    let mut repo = TestRepo::init(tmp.path().join("upstream"));
    let lines = |first: &str, middle: &str, last: &str| {
        format!("{first}\n2\n3\n4\n{middle}\n6\n7\n8\n{last}\n")
    };
    repo.write("flag.go", lines("1", "5", "9"));
    repo.write("README.md", "flags\n");
    let base = repo.commit("Add flag.go");
    repo.branch("topic").checkout("topic");
    repo.write("flag.go", lines("one", "5", "9"));
    let topic = repo.commit("Spell out the first line");
    repo.checkout("main");
    repo.write("flag.go", lines("1", "5", "nine"));
    let main = repo.commit("Spell out the last line");
    // Both sides changed flag.go: the merge result is neither parent's file.
    let both = repo.merge("topic", "Merge topic");

    repo.branch("side").checkout("side");
    repo.write("flag.go", lines("one", "five", "nine"));
    let side = repo.commit("Spell out the middle line");
    repo.checkout("main");
    repo.write("README.md", "flags, spelled out\n");
    let readme = repo.commit("Touch the readme");
    // flag.go is the side's: TREESAME to the second parent.
    let took_side = repo.merge("side", "Merge side");
    let t = TestRoot::new(tmp.path().join("root"), &[(PAYMENTS, &repo)]);
    sync(&t);
    let mut ctx = session(&t);
    let log = |ctx: &mut Ctx, more: Value| {
        served(&ok(
            ctx,
            with(
                &json!({ "op": "log", "repo": [PAYMENTS], "path": "flag.go" }),
                more,
            ),
        ))
    };

    assert_eq!(
        log(&mut ctx, json!({})),
        hexes(&[side, both, main, topic, base])
    );
    assert_eq!(
        log(&mut ctx, json!({ "first_parent": false })),
        hexes(&[side, both, main, topic, base])
    );
    // The most recent commit that changed flag.go as of the first merge is that merge.
    assert_eq!(
        log(&mut ctx, json!({ "until": hex(&both), "limit": 1 })),
        hexes(&[both])
    );
    // Paged one at a time, the merge is a cursor like any other commit.
    let one_by_one: Vec<String> = pages(
        &mut ctx,
        &json!({ "op": "log", "repo": [PAYMENTS], "path": "flag.go", "limit": 1 }),
    )
    .iter()
    .flat_map(served)
    .collect();
    assert_eq!(one_by_one, hexes(&[side, both, main, topic, base]));
    // On the chain a merge counts against its first parent only.
    assert_eq!(
        log(&mut ctx, json!({ "first_parent": true })),
        hexes(&[took_side, both, main, base])
    );
    // Without a path, merges stay out of the walk off the chain.
    let all = served(&ok(
        &mut ctx,
        json!({ "op": "log", "repo": [PAYMENTS], "first_parent": false }),
    ));
    assert_eq!(all, hexes(&[readme, side, main, topic, base]));
    // `git log -S` shows no merge either: pickaxe names the commits that made the lines.
    assert_eq!(
        served(&ok(
            &mut ctx,
            json!({ "op": "pickaxe", "repo": [PAYMENTS], "path": "flag.go", "query": "one" })
        )),
        hexes(&[topic])
    );
}

#[test]
fn log_follows_the_chain_and_narrows_by_path_and_symbol() {
    let r = rich();
    let mut ctx = session(&r.t);
    let p = &r.p;
    let log = |ctx: &mut Ctx, more: Value| {
        served(&ok(
            ctx,
            with(&json!({ "op": "log", "repo": [PAYMENTS] }), more),
        ))
    };

    // No filter: the first-parent chain, head first. The merge counts once.
    let whole = ok(&mut ctx, json!({ "op": "log", "repo": [PAYMENTS] }));
    assert_eq!(served(&whole), r.chain());
    assert!(
        whole.get("resolved").is_none(),
        "no When argument was given"
    );
    assert!(whole.get("signals").is_none(), "no author filter was given");
    assert!(whole.get("blame").is_none() && whole.get("groups").is_none());
    // Concise: a location and two typed fields, nothing else.
    assert_eq!(
        whole["commits"][1],
        json!({ "loc": { "repo": PAYMENTS, "commit": hex(&r.m) },
                "time": "2024-02-15T10:00:00Z", "subject": "Merge feature" })
    );

    // `first_parent: false`: every non-merge commit, by committer time descending.
    assert_eq!(log(&mut ctx, json!({ "first_parent": false })), r.all());
    assert_eq!(log(&mut ctx, json!({ "first_parent": true })), r.chain());

    // A path: a file, a directory, a glob. Narrowed to a path, the default is every
    // commit that changed it (decision 57), as `git log -- <path>`: the non-merge
    // commits, and a merge only where the path differs from every parent.
    assert_eq!(
        log(&mut ctx, json!({ "path": "src/price.rs" })),
        hexes(&[p[3], p[1], p[0]])
    );
    assert_eq!(
        log(&mut ctx, json!({ "path": "src" })),
        // Both sides changed src, so the merge is not the same as either parent.
        hexes(&[p[4], r.m, p[3], r.f[1], r.f[0], p[2], p[1], p[0]])
    );
    assert_eq!(
        log(&mut ctx, json!({ "path": "src", "first_parent": true })),
        hexes(&[p[4], r.m, p[3], p[2], p[1], p[0]])
    );
    assert_eq!(log(&mut ctx, json!({ "path": "*.md" })), hexes(&[p[0]]));
    assert_eq!(
        log(&mut ctx, json!({ "path": "**/round.rs" })),
        hexes(&[p[4], p[2]])
    );
    // By default the branch's own commits changed the discount, each under its own
    // author; on the chain the merge is the commit that brought it in.
    assert_eq!(
        log(&mut ctx, json!({ "path": "src/discount.rs" })),
        hexes(&[r.f[1], r.f[0]])
    );
    assert_eq!(
        log(
            &mut ctx,
            json!({ "path": "src/discount.rs", "first_parent": false })
        ),
        hexes(&[r.f[1], r.f[0]])
    );
    assert_eq!(
        log(
            &mut ctx,
            json!({ "path": "src/discount.rs", "first_parent": true })
        ),
        hexes(&[r.m])
    );
    assert_eq!(
        log(&mut ctx, json!({ "path": "no/such/dir" })),
        Vec::<String>::new()
    );

    // A symbol inside a path: the commits that touched it.
    assert_eq!(
        log(
            &mut ctx,
            json!({ "path": "src/price.rs", "symbol": "price" })
        ),
        hexes(&[p[1], p[0]])
    );
    assert_eq!(
        log(&mut ctx, json!({ "path": "src/price.rs", "symbol": "tax" })),
        hexes(&[p[3], p[0]])
    );
    assert_eq!(
        log(&mut ctx, json!({ "path": "src", "symbol": "round_up" })),
        hexes(&[p[4], p[2]])
    );
    assert_eq!(
        log(
            &mut ctx,
            json!({ "path": "src/round.rs", "symbol": "price" })
        ),
        Vec::<String>::new(),
        "the symbol is looked for inside the path"
    );

    // The ref: the default one by any of its names; one that is not tracked is an error.
    assert_eq!(log(&mut ctx, json!({ "ref": "main" })), r.chain());
    assert_eq!(log(&mut ctx, json!({ "ref": MAIN })), r.chain());
    assert_eq!(log(&mut ctx, json!({ "ref": "HEAD" })), r.chain());
    assert_eq!(
        code(
            &mut ctx,
            json!({ "op": "log", "repo": [PAYMENTS], "ref": "side" })
        ),
        "not_found"
    );

    // Several repositories: by a glob, by default, and by name; repository id
    // ascending, each in its own order.
    let both: Vec<String> = r.chain().into_iter().chain(r.web_chain()).collect();
    assert_eq!(served(&ok(&mut ctx, json!({ "op": "log" }))), both);
    assert_eq!(
        served(&ok(
            &mut ctx,
            json!({ "op": "log", "repo": ["example.test/*/*"] })
        )),
        both
    );
    assert_eq!(
        served(&ok(
            &mut ctx,
            json!({ "op": "log", "repo": [WEB, PAYMENTS] })
        )),
        both
    );
    assert_eq!(
        served(&ok(&mut ctx, json!({ "op": "log", "repo": [WEB] }))),
        r.web_chain()
    );
    // A glob may match nothing, and then the list is there and empty.
    assert_eq!(
        ok(
            &mut ctx,
            json!({ "op": "log", "repo": ["nowhere.test/*/*"] })
        ),
        json!({ "more": false, "commits": [] })
    );
}

/// `ref` chooses which tracked ref of a repository a call is about: its chain, its
/// indexed head as the default upper bound, and the ref named under `resolved`.
#[test]
fn the_ref_argument_chooses_the_tracked_ref() {
    const SIDE: &str = "refs/heads/side";
    let r = rich_tracking(&["HEAD", SIDE]);
    let mut ctx = session(&r.t);
    let p = &r.p;
    let payments = json!({ "op": "log", "repo": [PAYMENTS] });
    let on_side: Vec<String> = std::iter::once(hex(&r.side)).chain(r.chain()).collect();

    // The default is the first tracked ref.
    assert_eq!(served(&ok(&mut ctx, payments.clone())), r.chain());
    for name in ["side", SIDE] {
        assert_eq!(
            served(&ok(&mut ctx, with(&payments, json!({ "ref": name })))),
            on_side,
            "{name}"
        );
    }
    // A date resolves on the chain of that ref, and the entry names it.
    let dated = ok(
        &mut ctx,
        with(
            &payments,
            json!({ "ref": "side", "since": "2024-03-02", "until": "2024-03-31" }),
        ),
    );
    assert_eq!(served(&dated), [hex(&r.side)]);
    assert_eq!(
        dated["resolved"],
        json!([
            { "input": "2024-03-02", "as": "date", "repo": PAYMENTS, "ref": SIDE,
              "commit": hex(&p[4]), "commit_time": "2024-03-01T10:00:00Z" },
            { "input": "2024-03-31", "as": "date", "repo": PAYMENTS, "ref": SIDE,
              "commit": hex(&r.side), "commit_time": "2024-03-02T10:00:00Z" },
            // The ref itself, after the bounds: its full name and its indexed head.
            { "input": "side", "as": "ref", "repo": PAYMENTS, "ref": SIDE,
              "commit": hex(&r.side), "commit_time": "2024-03-02T10:00:00Z" },
        ])
    );
    // A tracked ref as a bound means its indexed head, under its own name.
    let between = ok(
        &mut ctx,
        with(&payments, json!({ "since": "main", "until": "side" })),
    );
    assert_eq!(served(&between), [hex(&r.side)]);
    assert_eq!(between["resolved"][0]["ref"], MAIN);
    assert_eq!(between["resolved"][1]["ref"], SIDE);
    assert_eq!(between["resolved"][1]["as"], "ref");

    // The other ops read the same ref.
    let blame = json!({ "op": "blame", "repo": [PAYMENTS], "path": "side.txt" });
    assert_eq!(code(&mut ctx, blame.clone()), "not_found", "not on main");
    let spans = ok(&mut ctx, with(&blame, json!({ "ref": "side" })));
    assert_eq!(spans["blame"][0]["lines"], json!([1, 1]));
    assert_eq!(spans["blame"][0]["commit"]["loc"]["commit"], hex(&r.side));
    let pickaxe = json!({ "op": "pickaxe", "repo": [PAYMENTS], "query": "not merged" });
    assert_eq!(served(&ok(&mut ctx, pickaxe.clone())), Vec::<String>::new());
    assert_eq!(
        served(&ok(&mut ctx, with(&pickaxe, json!({ "ref": "side" })))),
        [hex(&r.side)]
    );
    let counted = |ctx: &mut Ctx, more: Value| {
        ok(
            ctx,
            with(
                &json!({ "op": "activity", "group_by": "repo", "repo": [PAYMENTS] }),
                more,
            ),
        )["groups"][0]["commits"]
            .clone()
    };
    assert_eq!(counted(&mut ctx, json!({})), 6);
    assert_eq!(counted(&mut ctx, json!({ "ref": "side" })), 7);

    // A cursor belongs to the ref it was issued for, and expires with that ref's head.
    let paged = with(&payments, json!({ "ref": "side", "limit": 3 }));
    let all: Vec<String> = pages(&mut ctx, &paged).iter().flat_map(served).collect();
    assert_eq!(all, on_side);
    let cursor = ok(&mut ctx, paged.clone())["cursor"].clone();
    assert_eq!(
        field(
            &mut ctx,
            with(&payments, json!({ "limit": 3, "cursor": cursor }))
        ),
        "cursor",
        "the same call on the default ref is another call"
    );

    // A repository the default selected that does not track the ref is left out, and
    // `resolved` lists the one that answered. Named outright it must answer.
    let everywhere = ok(&mut ctx, json!({ "op": "log", "ref": "side" }));
    assert_eq!(served(&everywhere), on_side);
    assert_eq!(
        everywhere["resolved"],
        json!([{ "input": "side", "as": "ref", "repo": PAYMENTS, "ref": SIDE,
                 "commit": hex(&r.side), "commit_time": "2024-03-02T10:00:00Z" }])
    );
    let e = err(
        &mut ctx,
        json!({ "op": "log", "repo": [PAYMENTS, WEB], "ref": "side" }),
    );
    assert_eq!(e.code(), "not_found");
    assert!(e.to_string().contains(WEB), "{e}");
    assert_eq!(
        code(
            &mut ctx,
            json!({ "op": "log", "repo": ["example.test/acme/w*"], "ref": "side" })
        ),
        "not_found",
        "no selected repository tracks it"
    );
    assert_eq!(
        code(&mut ctx, with(&payments, json!({ "ref": "feature" }))),
        "not_found",
        "the branch exists in the mirror and is not tracked"
    );
}

#[test]
fn since_is_exclusive_until_is_inclusive_and_both_are_listed_under_resolved() {
    let r = rich();
    let mut ctx = session(&r.t);
    let p = &r.p;
    let payments = json!({ "op": "log", "repo": [PAYMENTS] });

    // Commit ids, full and short.
    let by_id = ok(
        &mut ctx,
        with(
            &payments,
            json!({ "since": hex(&p[1]), "until": hex(&p[3]) }),
        ),
    );
    assert_eq!(served(&by_id), hexes(&[p[3], p[2]]));
    assert_eq!(
        by_id["resolved"],
        json!([
            resolved(
                &hex(&p[1]),
                "commit",
                PAYMENTS,
                &p[1],
                "2024-01-20T10:00:00Z"
            ),
            resolved(
                &hex(&p[3]),
                "commit",
                PAYMENTS,
                &p[3],
                "2024-02-12T10:00:00Z"
            ),
        ])
    );
    let short = &hex(&p[3])[..9];
    let by_short = ok(&mut ctx, with(&payments, json!({ "until": short })));
    assert_eq!(served(&by_short), hexes(&[p[3], p[2], p[1], p[0]]));
    assert_eq!(
        by_short["resolved"],
        json!([resolved(
            short,
            "commit",
            PAYMENTS,
            &p[3],
            "2024-02-12T10:00:00Z"
        )])
    );

    // A ref means its indexed head.
    let by_ref = ok(
        &mut ctx,
        with(&payments, json!({ "since": hex(&r.m), "until": "main" })),
    );
    assert_eq!(served(&by_ref), hexes(&[p[4]]));
    assert_eq!(
        by_ref["resolved"][1],
        resolved("main", "ref", PAYMENTS, &p[4], "2024-03-01T10:00:00Z")
    );

    // A commit on the merged branch as the upper bound: its own first-parent chain.
    assert_eq!(
        served(&ok(
            &mut ctx,
            with(&payments, json!({ "until": hex(&r.f[1]) }))
        )),
        hexes(&[r.f[1], r.f[0], p[2], p[1], p[0]])
    );

    // Dates, over both repositories: one entry per argument and repository, `since`
    // first, each by repository.
    let february = json!({ "op": "log", "since": "2024-02-01", "until": "2024-02-29" });
    let by_date = ok(&mut ctx, february.clone());
    assert_eq!(served(&by_date), hexes(&[r.m, p[3], p[2], r.w[1]]));
    assert_eq!(
        by_date["resolved"],
        json!([
            resolved(
                "2024-02-01",
                "date",
                PAYMENTS,
                &p[1],
                "2024-01-20T10:00:00Z"
            ),
            resolved("2024-02-01", "date", WEB, &r.w[0], "2024-01-10T10:00:00Z"),
            resolved("2024-02-29", "date", PAYMENTS, &r.m, "2024-02-15T10:00:00Z"),
            resolved("2024-02-29", "date", WEB, &r.w[1], "2024-02-20T10:00:00Z"),
        ])
    );
    // The same range off the chain: what the upper bound reaches and the lower does not.
    assert_eq!(
        served(&ok(
            &mut ctx,
            with(&february, json!({ "first_parent": false }))
        )),
        hexes(&[p[3], r.f[1], r.f[0], p[2], r.w[1]])
    );

    // A date no commit is older than means "from the beginning" there, and has no
    // commit to list. Here that is web only.
    let early = ok(&mut ctx, json!({ "op": "log", "since": "2024-01-08" }));
    assert_eq!(
        served(&early),
        hexes(&[p[4], r.m, p[3], p[2], p[1], r.w[2], r.w[1], r.w[0]])
    );
    assert_eq!(
        early["resolved"],
        json!([resolved(
            "2024-01-08",
            "date",
            PAYMENTS,
            &p[0],
            "2024-01-05T10:00:00Z"
        )])
    );
    // An upper bound before the oldest commit leaves a repository without commits.
    let ancient = ok(&mut ctx, json!({ "op": "log", "until": "2024-01-07" }));
    assert_eq!(served(&ancient), hexes(&[p[0]]));
    assert_eq!(
        ancient["resolved"],
        json!([resolved(
            "2024-01-07",
            "date",
            PAYMENTS,
            &p[0],
            "2024-01-05T10:00:00Z"
        )])
    );
    assert_eq!(
        ok(&mut ctx, json!({ "op": "log", "until": "2023-06-01" })),
        json!({ "more": false, "commits": [] })
    );
    // A lower bound at or after the upper one: an empty range, with both listed.
    let inverted = ok(
        &mut ctx,
        with(
            &payments,
            json!({ "since": hex(&p[3]), "until": hex(&p[1]) }),
        ),
    );
    assert_eq!(served(&inverted), Vec::<String>::new());
    assert_eq!(inverted["resolved"].as_array().unwrap().len(), 2);

    // What is not a date, a commit or a ref of a selected repository is an error,
    // and so is a commit no tracked ref reaches.
    assert_eq!(
        code(&mut ctx, with(&payments, json!({ "until": "no-such-ref" }))),
        "not_found"
    );
    assert_eq!(
        code(
            &mut ctx,
            with(&payments, json!({ "since": "0123456789abcdef" }))
        ),
        "not_found"
    );
    // A commit belongs to the repository that has it. The others have nothing in
    // range, and `resolved` names the one that answered.
    let elsewhere = ok(&mut ctx, json!({ "op": "log", "until": hex(&p[3]) }));
    assert_eq!(served(&elsewhere), hexes(&[p[3], p[2], p[1], p[0]]));
    assert_eq!(
        elsewhere["resolved"],
        json!([resolved(
            &hex(&p[3]),
            "commit",
            PAYMENTS,
            &p[3],
            "2024-02-12T10:00:00Z"
        )]),
        "the commit is in payments and not in web"
    );
    assert_eq!(
        code(
            &mut ctx,
            json!({ "op": "log", "until": "0123456789abcdef" })
        ),
        "not_found",
        "no repository has it"
    );
    // GC-6: a commit of an untracked branch is not this repository's, though the
    // mirror holds it.
    for bound in ["since", "until"] {
        let unreached = err(&mut ctx, with(&payments, json!({ bound: hex(&r.side) })));
        assert_eq!(unreached.code(), "not_found", "{bound}: {unreached}");
    }
}

#[test]
fn log_filters_by_author_and_reports_signals() {
    let r = rich();
    let mut ctx = session(&r.t);
    let p = &r.p;
    let by = |ctx: &mut Ctx, author: Value, more: Value| {
        ok(ctx, with(&json!({ "op": "log", "author": author }), more))
    };
    // Every commit of both chains was looked at; three carry a signal.
    let signals = json!({ "commits": 9, "with_signal": 3 });

    // A person, after mailmap: by name, by address, by both, whatever the case.
    for person in [
        "Grace Fixture",
        "grace@example.test",
        "GRACE fixture",
        "Grace Fixture <grace@example.test>",
    ] {
        let grace = by(&mut ctx, json!({ "person": person }), json!({}));
        assert_eq!(served(&grace), hexes(&[p[1], r.w[2]]), "{person}");
        assert_eq!(grace["signals"], signals, "{person}");
    }
    // The address the commit was written under is not the person's any more.
    assert_eq!(
        served(&by(
            &mut ctx,
            json!({ "person": "grace.old@example.test" }),
            json!({})
        )),
        Vec::<String>::new()
    );

    // The kind of a commit comes from its attribution signals; none is unknown.
    let ai = by(&mut ctx, json!({ "kind": "ai" }), json!({}));
    assert_eq!(served(&ai), hexes(&[p[2], r.w[1]]));
    assert_eq!(ai["signals"], signals);
    assert_eq!(
        served(&by(&mut ctx, json!({ "kind": "human" }), json!({}))),
        hexes(&[p[3]])
    );
    assert_eq!(
        served(&by(&mut ctx, json!({ "kind": "unknown" }), json!({}))),
        hexes(&[p[4], r.m, p[1], p[0], r.w[2], r.w[0]])
    );
    assert_eq!(
        served(&by(&mut ctx, json!({ "kind": "mixed" }), json!({}))),
        Vec::<String>::new()
    );

    // The tool and the model, as the trailer wrote them.
    assert_eq!(
        served(&by(&mut ctx, json!({ "agent": "codex" }), json!({}))),
        hexes(&[p[2], r.w[1]])
    );
    assert_eq!(
        served(&by(&mut ctx, json!({ "model": "openai/gpt-5" }), json!({}))),
        hexes(&[p[2], r.w[1]])
    );
    assert_eq!(
        served(&by(&mut ctx, json!({ "model": "openai/*" }), json!({}))),
        hexes(&[p[2], r.w[1]])
    );
    assert_eq!(
        served(&by(&mut ctx, json!({ "model": "anthropic/*" }), json!({}))),
        Vec::<String>::new()
    );
    // Off the chain the branch's own commits are looked at, one of them co-authored
    // by a tool.
    let claude = by(
        &mut ctx,
        json!({ "agent": "claude" }),
        json!({ "first_parent": false }),
    );
    assert_eq!(served(&claude), hexes(&[r.f[1]]));
    assert_eq!(
        claude["signals"],
        json!({ "commits": 10, "with_signal": 4 })
    );

    // Filters combine, with each other and with a path; signals count what the path
    // leaves, before the author filter.
    let combined = by(
        &mut ctx,
        json!({ "kind": "ai", "person": "ada@example.test" }),
        json!({ "path": "src", "repo": [PAYMENTS], "first_parent": true }),
    );
    assert_eq!(served(&combined), hexes(&[p[2]]));
    assert_eq!(
        combined["signals"],
        json!({ "commits": 6, "with_signal": 2 })
    );

    // `id` and `principal` describe authors of note lines; no commit has them.
    assert_eq!(
        field(
            &mut ctx,
            json!({ "op": "log", "author": { "id": "015ee0e9" } })
        ),
        "author.id"
    );
    assert_eq!(
        field(
            &mut ctx,
            json!({ "op": "activity", "group_by": "kind", "author": { "principal": "alex" } })
        ),
        "author.principal"
    );
    assert_eq!(
        field(&mut ctx, json!({ "op": "log", "author": {} })),
        "author"
    );
}

#[test]
fn detailed_adds_the_fields_below_the_line_and_concise_has_none_of_them() {
    let r = rich();
    let mut ctx = session(&r.t);
    let p = &r.p;
    let concise = ok(&mut ctx, json!({ "op": "log", "repo": [PAYMENTS] }));
    let detailed = ok(
        &mut ctx,
        json!({ "op": "log", "repo": [PAYMENTS], "verbosity": "detailed" }),
    );
    assert_eq!(served(&concise), served(&detailed));
    for commit in concise["commits"].as_array().unwrap() {
        let keys: Vec<&str> = commit
            .as_object()
            .unwrap()
            .keys()
            .map(String::as_str)
            .collect();
        assert_eq!(keys, ["loc", "subject", "time"]);
    }
    for commit in detailed["commits"].as_array().unwrap() {
        let keys: Vec<&str> = commit
            .as_object()
            .unwrap()
            .keys()
            .map(String::as_str)
            .collect();
        assert_eq!(
            keys,
            [
                "author", "body", "contrib", "files", "loc", "parents", "subject", "symbols",
                "time"
            ]
        );
    }
    let commits = detailed["commits"].as_array().unwrap();

    // p2: a body, an added file, an added symbol, a tool and a model.
    assert_eq!(
        commits[3],
        json!({
            "loc": { "repo": PAYMENTS, "commit": hex(&p[2]) },
            "time": "2024-02-03T10:00:00Z",
            "subject": "Add rounding",
            "author": { "name": "Ada Fixture", "email": "ada@example.test" },
            "parents": [hex(&p[1])],
            "body": "The body of the message.\n\nAssisted-by: codex:openai/gpt-5",
            "files": [{ "path": "src/round.rs", "status": "A", "added": 3, "deleted": 0 }],
            "symbols": [{ "path": "src/round.rs", "symbol": "round_up", "touch": "A" }],
            "contrib": [{ "kind": "ai", "tool": "codex", "model": "openai/gpt-5",
                          "signal": "assisted-by", "tier": 2 }]
        })
    );
    // The merge: two parents, and what it brought in against the first one.
    assert_eq!(commits[1]["parents"], json!([hex(&p[3]), hex(&r.f[1])]));
    assert_eq!(
        commits[1]["files"],
        json!([{ "path": "src/discount.rs", "status": "A", "added": 3, "deleted": 0 }])
    );
    assert_eq!(commits[1]["body"], "");
    // An empty contrib list: no attribution signal, which means unknown.
    assert_eq!(commits[1]["contrib"], json!([]));
    assert_eq!(commits[0]["contrib"], json!([]));
    // p1: the author as the commit wrote it, a modified symbol.
    assert_eq!(
        commits[4]["author"],
        json!({ "name": "Grace Old", "email": "grace.old@example.test" })
    );
    assert_eq!(
        commits[4]["symbols"],
        json!([{ "path": "src/price.rs", "symbol": "price", "touch": "M" }])
    );
    assert_eq!(
        commits[4]["files"],
        json!([{ "path": "src/price.rs", "status": "M", "added": 1, "deleted": 1 }])
    );
    // p3: a human co-author.
    assert_eq!(
        commits[2]["contrib"],
        json!([{ "kind": "human", "name": "Grace Fixture",
                 "signal": "co-authored-by", "tier": 3 }])
    );
    // The root commit has no parent.
    assert_eq!(commits[5]["parents"], json!([]));
    assert_eq!(
        commits[5]["files"]
            .as_array()
            .unwrap()
            .iter()
            .map(|f| f["path"].as_str().unwrap())
            .collect::<Vec<_>>(),
        [".mailmap", "README.md", "src/price.rs"]
    );

    // The other lists carry the same commits at the same two levels.
    let blame = json!({ "op": "blame", "repo": [PAYMENTS], "path": "src/round.rs" });
    let spans = ok(&mut ctx, blame.clone());
    assert_eq!(
        spans["blame"][0]["commit"].as_object().unwrap().len(),
        3,
        "{spans}"
    );
    let spans = ok(&mut ctx, with(&blame, json!({ "verbosity": "detailed" })));
    assert_eq!(spans["blame"][0]["commit"], commits[3]);
    let found = ok(
        &mut ctx,
        json!({ "op": "pickaxe", "repo": [PAYMENTS], "query": MARKER, "verbosity": "detailed" }),
    );
    assert_eq!(found["commits"], json!([commits[0], commits[3]]));
}

#[test]
fn log_pages_to_the_end_across_repositories() {
    let mut r = rich();
    let mut ctx = session(&r.t);
    let everything: Vec<String> = r.chain().into_iter().chain(r.web_chain()).collect();

    for limit in [1, 2, 3, 4, 9, 200] {
        let args = json!({ "op": "log", "limit": limit });
        let all = pages(&mut ctx, &args);
        let got: Vec<String> = all.iter().flat_map(served).collect();
        assert_eq!(got, everything, "limit {limit}");
        assert_eq!(all.len(), everything.len().div_ceil(limit), "limit {limit}");
        for page in &all[..all.len() - 1] {
            assert_eq!(served(page).len(), limit, "only the last page is short");
        }
    }
    // The same with filters, a range and the other order.
    let filtered = json!({
        "op": "log", "first_parent": false, "path": "src", "since": "2024-01-08",
        "author": { "kind": "unknown" }, "limit": 2
    });
    let all = pages(&mut ctx, &filtered);
    let got: Vec<String> = all.iter().flat_map(served).collect();
    assert_eq!(
        got,
        served(&ok(&mut ctx, with(&filtered, json!({ "limit": 200 }))))
    );
    assert_eq!(got, hexes(&[r.p[4], r.m, r.f[0], r.p[1]]));
    for page in &all {
        // `resolved` and `signals` are on every page, and the same.
        assert_eq!(page["resolved"], all[0]["resolved"]);
        // Seven commits of payments under src after p0 (the merge among them, its src
        // differing from both parents) and one of web; p3, f2, p2 and w1 carry a signal.
        assert_eq!(page["signals"], json!({ "commits": 8, "with_signal": 4 }));
    }

    // `limit` and `verbosity` may change between pages; anything else is another call.
    let args = json!({ "op": "log", "limit": 4 });
    let first = ok(&mut ctx, args.clone());
    let cursor = first["cursor"].clone();
    let second = ok(
        &mut ctx,
        json!({ "op": "log", "limit": 3, "verbosity": "detailed", "cursor": cursor }),
    );
    assert_eq!(served(&second), everything[4..7]);
    assert!(second["commits"][0]["author"].is_object());
    assert_eq!(
        field(
            &mut ctx,
            json!({ "op": "log", "path": "src", "cursor": cursor })
        ),
        "cursor"
    );
    assert_eq!(
        field(
            &mut ctx,
            json!({ "op": "log", "repo": [PAYMENTS], "cursor": cursor })
        ),
        "cursor"
    );
    assert_eq!(
        field(
            &mut ctx,
            json!({ "op": "activity", "group_by": "repo", "cursor": cursor })
        ),
        "cursor"
    );
    for junk in ["next", "Zm9v", "20"] {
        assert_eq!(
            field(&mut ctx, json!({ "op": "log", "cursor": junk })),
            "cursor",
            "{junk}"
        );
    }

    // A push to either repository is indexed: the cursor has expired, for every op.
    let blame = json!({ "op": "blame", "repo": [WEB], "path": "index.html", "limit": 1 });
    let blame_cursor = ok(&mut ctx, blame.clone())["cursor"].clone();
    let groups = json!({ "op": "activity", "group_by": "month", "limit": 1 });
    let groups_cursor = ok(&mut ctx, groups.clone())["cursor"].clone();
    let pickaxe = json!({ "op": "pickaxe", "query": MARKER, "limit": 1 });
    let pickaxe_cursor = ok(&mut ctx, pickaxe.clone())["cursor"].clone();

    r.web.write("index.html", "<p>new</p>\n");
    r.web.set_time(at("2024-04-01T10:00:00Z"));
    let pushed = r.web.commit("Start over");
    sync(&r.t);
    for (args, cursor) in [
        (&args, &cursor),
        (&blame, &blame_cursor),
        (&groups, &groups_cursor),
        (&pickaxe, &pickaxe_cursor),
    ] {
        let expired = err(&mut ctx, with(args, json!({ "cursor": cursor })));
        assert_eq!(expired.code(), "cursor_expired", "{args}: {expired}");
        assert_eq!(expired.to_json()["error"]["code"], "cursor_expired");
    }
    // The call made again starts at the new head.
    let again = ok(&mut ctx, json!({ "op": "log", "repo": [WEB], "limit": 1 }));
    assert_eq!(served(&again), [hex(&pushed)]);
    // A push to a repository the call does not read leaves its cursor alone.
    let payments_only = json!({ "op": "log", "repo": [PAYMENTS], "limit": 5 });
    let cursor = ok(&mut ctx, payments_only.clone())["cursor"].clone();
    r.web.write("index.html", "<p>newer</p>\n");
    r.web.commit("Again");
    sync(&r.t);
    let rest = ok(&mut ctx, with(&payments_only, json!({ "cursor": cursor })));
    assert_eq!(served(&rest), hexes(&[r.p[0]]));
    assert_eq!(rest["more"], false);
    // The payments repository itself was not touched by any of this.
    assert_eq!(r.payments.head(), r.p[4]);
}

// ---------------------------------------------------------------------------
// blame
// ---------------------------------------------------------------------------

#[test]
fn blame_names_the_commit_of_each_span_in_line_order() {
    let r = rich();
    let mut ctx = session(&r.t);
    let p = &r.p;
    let price = json!({ "op": "blame", "repo": [PAYMENTS], "path": "src/price.rs" });
    let spans = |value: &Value| -> Vec<(u64, u64, String)> {
        value["blame"]
            .as_array()
            .unwrap()
            .iter()
            .map(|span| {
                (
                    span["lines"][0].as_u64().unwrap(),
                    span["lines"][1].as_u64().unwrap(),
                    span["commit"]["loc"]["commit"]
                        .as_str()
                        .unwrap()
                        .to_string(),
                )
            })
            .collect()
    };
    let at_head = vec![
        (1, 1, hex(&p[0])),
        (2, 2, hex(&p[1])),
        (3, 5, hex(&p[0])),
        (6, 6, hex(&p[3])),
        (7, 7, hex(&p[0])),
    ];

    // The whole file at the indexed head.
    let whole = ok(&mut ctx, price.clone());
    assert_eq!(spans(&whole), at_head);
    assert_eq!(whole["more"], false);
    assert!(whole.get("resolved").is_none());
    assert!(whole.get("commits").is_none() && whole.get("signals").is_none());
    assert_eq!(
        whole["blame"][1],
        json!({ "lines": [2, 2],
                "commit": { "loc": { "repo": PAYMENTS, "commit": hex(&p[1]) },
                            "time": "2024-01-20T10:00:00Z", "subject": "Raise the price" } })
    );

    // A span of lines: cut at both ends, and at the end of the file.
    assert_eq!(
        spans(&ok(&mut ctx, with(&price, json!({ "lines": [2, 6] })))),
        at_head[1..4]
    );
    assert_eq!(
        spans(&ok(&mut ctx, with(&price, json!({ "lines": [4, 4] })))),
        [(4, 4, hex(&p[0]))]
    );
    assert_eq!(
        spans(&ok(&mut ctx, with(&price, json!({ "lines": [6, 500] })))),
        at_head[3..]
    );

    // `until` is the revision blame reads: a commit, a ref, a date.
    let at_p1 = vec![(1, 1, hex(&p[0])), (2, 2, hex(&p[1])), (3, 7, hex(&p[0]))];
    let older = ok(&mut ctx, with(&price, json!({ "until": hex(&p[1]) })));
    assert_eq!(spans(&older), at_p1);
    assert_eq!(
        older["resolved"],
        json!([resolved(
            &hex(&p[1]),
            "commit",
            PAYMENTS,
            &p[1],
            "2024-01-20T10:00:00Z"
        )])
    );
    let dated = ok(&mut ctx, with(&price, json!({ "until": "2024-02-05" })));
    assert_eq!(spans(&dated), at_p1);
    assert_eq!(
        dated["resolved"],
        json!([resolved(
            "2024-02-05",
            "date",
            PAYMENTS,
            &p[2],
            "2024-02-03T10:00:00Z"
        )])
    );
    assert_eq!(
        spans(&ok(
            &mut ctx,
            with(
                &price,
                json!({ "until": "main", "ref": "main", "first_parent": true })
            )
        )),
        at_head
    );
    // A file that only exists on the merged branch, read at a commit of that branch.
    assert_eq!(
        spans(&ok(
            &mut ctx,
            json!({ "op": "blame", "repo": [PAYMENTS], "path": "src/discount.rs",
                    "until": hex(&r.f[1]) })
        )),
        [
            (1, 1, hex(&r.f[0])),
            (2, 2, hex(&r.f[1])),
            (3, 3, hex(&r.f[0]))
        ]
    );

    // Paging: spans in line order, one cursor after another.
    for limit in [1, 2, 5] {
        let all = pages(&mut ctx, &with(&price, json!({ "limit": limit })));
        let got: Vec<(u64, u64, String)> = all.iter().flat_map(spans).collect();
        assert_eq!(got, at_head, "limit {limit}");
        assert_eq!(all.len(), 5usize.div_ceil(limit));
    }

    // What blame cannot do.
    assert_eq!(
        code(&mut ctx, with(&price, json!({ "path": "src/absent.rs" }))),
        "not_found"
    );
    assert_eq!(
        code(&mut ctx, with(&price, json!({ "path": "src" }))),
        "not_found",
        "a directory is not a file"
    );
    assert_eq!(
        code(&mut ctx, with(&price, json!({ "until": hex(&r.side) }))),
        "not_found",
        "GC-6: no tracked ref reaches it"
    );
    assert_eq!(
        code(&mut ctx, with(&price, json!({ "until": "2023-06-01" }))),
        "not_found",
        "there is no revision to read before the first commit"
    );
    assert_eq!(
        code(
            &mut ctx,
            json!({ "op": "blame", "repo": [PAYMENTS], "path": "src/discount.rs",
                    "until": hex(&p[2]) })
        ),
        "not_found",
        "the file does not exist at that revision yet"
    );
    assert_eq!(
        code(
            &mut ctx,
            json!({ "op": "blame", "repo": ["example.test/acme/none"], "path": "a" })
        ),
        "not_found"
    );
    assert_eq!(
        field(&mut ctx, with(&price, json!({ "path": "src/*.rs" }))),
        "path"
    );
    assert_eq!(
        field(&mut ctx, with(&price, json!({ "lines": [8, 9] }))),
        "lines"
    );
    assert_eq!(
        field(&mut ctx, with(&price, json!({ "lines": [3, 2] }))),
        "lines"
    );
    // Arguments that do not apply to blame.
    assert_eq!(
        field(&mut ctx, with(&price, json!({ "since": "2024-01-01" }))),
        "since"
    );
    assert_eq!(
        field(
            &mut ctx,
            with(&price, json!({ "author": { "kind": "ai" } }))
        ),
        "author"
    );
    assert_eq!(
        field(&mut ctx, with(&price, json!({ "first_parent": false }))),
        "first_parent"
    );
    assert_eq!(
        field(&mut ctx, with(&price, json!({ "symbol": "price" }))),
        "symbol"
    );
    assert_eq!(
        field(&mut ctx, with(&price, json!({ "query": "price" }))),
        "query"
    );
    assert_eq!(
        field(&mut ctx, with(&price, json!({ "group_by": "month" }))),
        "group_by"
    );
    assert_eq!(
        field(&mut ctx, with(&price, json!({ "repo": [PAYMENTS, WEB] }))),
        "repo"
    );
    assert_eq!(
        field(
            &mut ctx,
            with(&price, json!({ "repo": ["example.test/acme/*"] }))
        ),
        "repo"
    );
    assert_eq!(
        field(&mut ctx, json!({ "op": "blame", "repo": [PAYMENTS] })),
        "path"
    );
    assert_eq!(
        field(&mut ctx, json!({ "op": "blame", "path": "src/price.rs" })),
        "repo"
    );
}

// ---------------------------------------------------------------------------
// pickaxe
// ---------------------------------------------------------------------------

/// A `detailed` answer is bounded per commit: the lists of files and symbols are cut
/// at a fixed number, and in a blame the detail of a commit stands on the first span
/// of the page that names it and is not repeated on the later ones.
#[test]
fn detail_is_bounded_per_commit_and_not_repeated_across_blame_spans() {
    let tmp = tempfile::tempdir().unwrap();
    let mut repo = TestRepo::init(tmp.path().join("upstream"));
    repo.write("notes.txt", "one\ntwo\nthree\nfour\nfive\n");
    let many = exograph::history::DETAIL_MAX_FILES + 40;
    for i in 0..many {
        repo.write(
            &format!("gen/f{i:04}.rs"),
            format!("pub fn f{i:04}() {{}}\n"),
        );
    }
    let wide = repo.commit("Add everything at once");
    repo.write("notes.txt", "one\ntwo\nTHREE\nfour\nfive\n");
    let narrow = repo.commit("Shout the third line");
    let t = TestRoot::new(tmp.path().join("root"), &[(PAYMENTS, &repo)]);
    sync(&t);
    let mut ctx = session(&t);

    let log = ok(
        &mut ctx,
        json!({"op": "log", "repo": [PAYMENTS], "verbosity": "detailed"}),
    );
    let first = &log["commits"][1];
    assert_eq!(first["loc"]["commit"], hex(&wide));
    let files = first["files"].as_array().unwrap();
    assert_eq!(files.len(), exograph::history::DETAIL_MAX_FILES);
    assert_eq!(
        files[0]["path"], "gen/f0000.rs",
        "the first in path order are kept"
    );
    let symbols = first["symbols"].as_array().unwrap();
    assert_eq!(symbols.len(), exograph::history::DETAIL_MAX_SYMBOLS);
    // The cut is flagged (rule 5): a list of exactly 500 is otherwise not known whole.
    assert_eq!(first["cut"], true, "{first}");
    // A commit under the caps is whole, and says nothing.
    assert_eq!(log["commits"][0]["files"].as_array().unwrap().len(), 1);
    assert!(log["commits"][0].get("cut").is_none());

    // Lines 1-2 and 4-5 are the wide commit's, line 3 the narrow one's: three spans.
    let blame = ok(
        &mut ctx,
        json!({"op": "blame", "repo": [PAYMENTS], "path": "notes.txt", "verbosity": "detailed"}),
    );
    let spans = blame["blame"].as_array().unwrap();
    let commits: Vec<&Value> = spans.iter().map(|s| &s["commit"]).collect();
    assert_eq!(
        commits
            .iter()
            .map(|c| c["loc"]["commit"].clone())
            .collect::<Vec<_>>(),
        [json!(hex(&wide)), json!(hex(&narrow)), json!(hex(&wide))]
    );
    assert!(commits[0]["files"].is_array() && commits[0]["author"].is_object());
    assert_eq!(commits[0]["cut"], true);
    assert!(commits[1]["files"].is_array());
    // The same commit again: named, with its time and subject, and nothing below.
    assert_eq!(commits[2]["subject"], "Add everything at once");
    for key in ["author", "parents", "body", "files", "symbols", "contrib"] {
        assert!(commits[2].get(key).is_none(), "{key} is not repeated");
    }
}

#[test]
fn pickaxe_finds_the_commits_that_add_or_remove_a_matching_line() {
    let r = rich();
    let mut ctx = session(&r.t);
    let p = &r.p;
    let find = |ctx: &mut Ctx, more: Value| ok(ctx, with(&json!({ "op": "pickaxe" }), more));

    // A literal, in every repository: added in p2 and w1, removed in p4. w2 kept the
    // line as it was.
    let marker = find(&mut ctx, json!({ "query": MARKER }));
    assert_eq!(served(&marker), hexes(&[p[4], p[2], r.w[1]]));
    assert_eq!(marker["more"], false);
    assert!(marker.get("signals").is_none() && marker.get("resolved").is_none());
    assert_eq!(
        served(&find(
            &mut ctx,
            json!({ "query": MARKER, "mode": "literal" })
        )),
        served(&marker)
    );
    // A literal is not a pattern, and case counts.
    assert_eq!(
        served(&find(&mut ctx, json!({ "query": "ROUNDING_.*" }))),
        Vec::<String>::new()
    );
    assert_eq!(
        served(&find(&mut ctx, json!({ "query": "rounding_marker" }))),
        Vec::<String>::new()
    );
    assert_eq!(
        served(&find(&mut ctx, json!({ "query": "x + 2" }))),
        hexes(&[p[4]])
    );

    // A regular expression, matched line by line.
    assert_eq!(
        served(&find(
            &mut ctx,
            json!({ "query": "ROUNDING_[A-Z]+$", "mode": "regex" })
        )),
        hexes(&[p[4], p[2]]),
        "in web the marker is not at the end of its line"
    );
    assert_eq!(
        served(&find(
            &mut ctx,
            json!({ "query": r"^\s+\d+$", "mode": "regex" })
        )),
        hexes(&[r.m, p[3], p[1], p[0]]),
        "a line that is one number: the merge brought one in"
    );
    assert_eq!(
        served(&find(
            &mut ctx,
            json!({ "query": "(?i)rounding_marker", "mode": "regex" })
        )),
        hexes(&[p[4], p[2], r.w[1]]),
        "an expression can ask for case to be folded"
    );
    assert_eq!(
        field(
            &mut ctx,
            json!({ "op": "pickaxe", "query": "(", "mode": "regex" })
        ),
        "query"
    );
    assert_eq!(
        served(&find(&mut ctx, json!({ "query": "(" }))),
        hexes(&[r.m, p[2], p[0], r.w[1]]),
        "the same text as a literal is fine"
    );

    // Narrowed by repository, path and range.
    assert_eq!(
        served(&find(&mut ctx, json!({ "query": MARKER, "repo": [WEB] }))),
        hexes(&[r.w[1]])
    );
    assert_eq!(
        served(&find(&mut ctx, json!({ "query": MARKER, "path": "src" }))),
        hexes(&[p[4], p[2]])
    );
    assert_eq!(
        served(&find(
            &mut ctx,
            json!({ "query": MARKER, "path": "*.html" })
        )),
        hexes(&[r.w[1]])
    );
    let ranged = find(
        &mut ctx,
        json!({ "query": MARKER, "since": "2024-02-10", "until": "2024-03-01" }),
    );
    assert_eq!(served(&ranged), hexes(&[p[4], r.w[1]]));
    assert_eq!(
        ranged["resolved"],
        json!([
            resolved(
                "2024-02-10",
                "date",
                PAYMENTS,
                &p[2],
                "2024-02-03T10:00:00Z"
            ),
            resolved("2024-02-10", "date", WEB, &r.w[0], "2024-01-10T10:00:00Z"),
            resolved(
                "2024-03-01",
                "date",
                PAYMENTS,
                &p[4],
                "2024-03-01T10:00:00Z"
            ),
            resolved("2024-03-01", "date", WEB, &r.w[1], "2024-02-20T10:00:00Z"),
        ])
    );
    assert_eq!(
        served(&find(
            &mut ctx,
            json!({ "query": MARKER, "repo": [PAYMENTS], "until": hex(&p[3]) })
        )),
        hexes(&[p[2]])
    );

    // On the chain the merge is what added the discount; off it, the branch is.
    assert_eq!(
        served(&find(&mut ctx, json!({ "query": "discount" }))),
        hexes(&[r.m])
    );
    assert_eq!(
        served(&find(
            &mut ctx,
            json!({ "query": "discount", "first_parent": false })
        )),
        hexes(&[r.f[0]])
    );
    // Narrowed to a path, the default is off the chain (decision 57).
    assert_eq!(
        served(&find(
            &mut ctx,
            json!({ "query": "discount", "path": "src/discount.rs" })
        )),
        hexes(&[r.f[0]])
    );
    assert_eq!(
        served(&find(
            &mut ctx,
            json!({ "query": "discount", "path": "src/discount.rs", "first_parent": true })
        )),
        hexes(&[r.m])
    );
    assert_eq!(
        served(&find(
            &mut ctx,
            json!({ "query": r"^\s+\d+$", "mode": "regex", "first_parent": false, "repo": [PAYMENTS] })
        )),
        hexes(&[p[3], r.f[1], r.f[0], p[1], p[0]])
    );

    // By author, with the signals of the range.
    let assisted = find(
        &mut ctx,
        json!({ "query": MARKER, "author": { "kind": "ai" } }),
    );
    assert_eq!(served(&assisted), hexes(&[p[2], r.w[1]]));
    assert_eq!(
        assisted["signals"],
        json!({ "commits": 9, "with_signal": 3 })
    );
    assert_eq!(
        served(&find(
            &mut ctx,
            json!({ "query": MARKER, "author": { "person": "grace@example.test" } })
        )),
        Vec::<String>::new()
    );

    // Paging, across the two repositories.
    for limit in [1, 2, 3] {
        let all = pages(
            &mut ctx,
            &json!({ "op": "pickaxe", "query": MARKER, "limit": limit, "author": { "kind": "unknown" } }),
        );
        let got: Vec<String> = all.iter().flat_map(served).collect();
        assert_eq!(got, hexes(&[p[4]]), "limit {limit}");
        let all = pages(
            &mut ctx,
            &json!({ "op": "pickaxe", "query": MARKER, "limit": limit }),
        );
        let got: Vec<String> = all.iter().flat_map(served).collect();
        assert_eq!(got, hexes(&[p[4], p[2], r.w[1]]), "limit {limit}");
        assert_eq!(all.len(), 3usize.div_ceil(limit), "limit {limit}");
    }
    let off_chain = json!({ "op": "pickaxe", "query": r"^\s+\d+$", "mode": "regex",
                            "first_parent": false, "limit": 2 });
    let got: Vec<String> = pages(&mut ctx, &off_chain)
        .iter()
        .flat_map(served)
        .collect();
    assert_eq!(got, hexes(&[p[3], r.f[1], r.f[0], p[1], p[0]]));

    // Arguments that belong to other ops.
    assert_eq!(field(&mut ctx, json!({ "op": "pickaxe" })), "query");
    assert_eq!(
        field(&mut ctx, json!({ "op": "log", "query": MARKER })),
        "query"
    );
    assert_eq!(
        field(&mut ctx, json!({ "op": "log", "mode": "regex" })),
        "mode"
    );
    assert_eq!(
        field(
            &mut ctx,
            json!({ "op": "pickaxe", "query": MARKER, "symbol": "price", "path": "src" })
        ),
        "symbol"
    );
    assert_eq!(
        field(
            &mut ctx,
            json!({ "op": "pickaxe", "query": MARKER, "lines": [1, 2] })
        ),
        "lines"
    );
}

/// The scan behind pickaxe stops after a fixed amount of work. The response has no
/// `truncated` field: a cut is `more: true` with a cursor that goes on, and a scan that
/// cannot go on is an error.
#[test]
fn a_pickaxe_scan_that_is_cut_goes_on_from_its_cursor_or_says_it_cannot() {
    let tmp = tempfile::tempdir().unwrap();
    let mut repo = TestRepo::init(tmp.path().join("upstream"));
    let half = SCAN_MAX_CHANGES / 2 + 100;
    let many = |repo: &TestRepo, dir: &str, count: usize| {
        for n in 0..count {
            repo.write(&format!("{dir}/f{n:05}.txt"), format!("filler {n}\n"));
        }
    };
    repo.write("first.txt", "token first\n");
    let first = repo.commit("First");
    many(&repo, "huge", SCAN_MAX_CHANGES + 1);
    let huge = repo.commit("More files than one scan may read");
    repo.write("middle.txt", "token middle\n");
    let middle = repo.commit("Middle");
    many(&repo, "a", half);
    let a = repo.commit("Half a scan of files");
    many(&repo, "b", half);
    repo.commit("Another half");
    repo.write("last.txt", "token last\n");
    let last = repo.commit("Last");
    let t = TestRoot::new(tmp.path().join("root"), &[(PAYMENTS, &repo)]);
    sync(&t);
    let mut ctx = session(&t);

    // Page 1: the newest match, then the cap is reached inside `a`.
    let args = json!({ "op": "pickaxe", "query": "token" });
    let one = ok(&mut ctx, args.clone());
    assert_eq!(served(&one), [hex(&last)]);
    assert_eq!(one["more"], true, "fewer than limit, and not the end");
    // Page 2 starts at `a` with the cap anew, passes it, and is cut inside `huge`.
    let two = ok(&mut ctx, with(&args, json!({ "cursor": one["cursor"] })));
    assert_eq!(served(&two), [hex(&middle)]);
    assert_eq!(two["more"], true);
    // Page 3 would start and stop in `huge`: the scan cannot get past it.
    let three = err(&mut ctx, with(&args, json!({ "cursor": two["cursor"] })));
    assert_eq!(three.code(), "not_indexed", "{three}");
    assert!(three.to_string().contains(&hex(&huge)), "{three}");
    assert!(three.to_string().contains("narrow it with path"), "{three}");

    // A page that got what it asked for was not cut.
    let exact = ok(
        &mut ctx,
        with(&args, json!({ "until": hex(&middle), "limit": 1 })),
    );
    assert_eq!(served(&exact), [hex(&middle)]);
    assert_eq!(exact["more"], true);
    // The page after it is the one that cannot go on.
    assert_eq!(
        code(
            &mut ctx,
            with(
                &args,
                json!({ "until": hex(&middle), "limit": 1, "cursor": exact["cursor"] })
            )
        ),
        "not_indexed"
    );
    // A range that starts in the commit that is too large fails at once.
    assert_eq!(
        code(&mut ctx, with(&args, json!({ "until": hex(&huge) }))),
        "not_indexed"
    );
    // Narrowing gets to the end, in one page.
    let narrowed = ok(&mut ctx, with(&args, json!({ "path": "*.txt" })));
    assert_eq!(
        served(&narrowed),
        hexes(&[last, middle, first]),
        "the top-level files only"
    );
    assert_eq!(narrowed["more"], false);
    let ranged = ok(&mut ctx, with(&args, json!({ "since": hex(&a) })));
    assert_eq!(served(&ranged), [hex(&last)]);
    assert_eq!(ranged["more"], false);

    // Off the chain the same: the scan goes on from the commit it was cut at.
    let off_chain = with(&args, json!({ "first_parent": false }));
    let one = ok(&mut ctx, off_chain.clone());
    assert_eq!(served(&one), [hex(&last)]);
    assert_eq!(one["more"], true);
    let two = ok(
        &mut ctx,
        with(&off_chain, json!({ "cursor": one["cursor"] })),
    );
    assert_eq!(served(&two), [hex(&middle)]);
    assert_eq!(two["more"], true);
    assert_eq!(
        code(
            &mut ctx,
            with(&off_chain, json!({ "cursor": two["cursor"] }))
        ),
        "not_indexed"
    );
}

// ---------------------------------------------------------------------------
// activity
// ---------------------------------------------------------------------------

#[test]
fn activity_counts_per_group_and_merges_repositories() {
    let r = rich();
    let mut ctx = session(&r.t);
    let groups = |ctx: &mut Ctx, group_by: &str, more: Value| {
        ok(
            ctx,
            with(&json!({ "op": "activity", "group_by": group_by }), more),
        )
    };
    let group = |key: &str, commits: u64, added: u64, deleted: u64, authors: u64| json!({ "key": key, "commits": commits, "added": added, "deleted": deleted, "authors": authors });
    let ada = "Ada Fixture <ada@example.test>";
    let grace = "Grace Fixture <grace@example.test>";

    // repo: one group per repository.
    let by_repo = groups(&mut ctx, "repo", json!({}));
    assert_eq!(
        by_repo,
        json!({ "more": false, "groups": [
            group(PAYMENTS, 6, 18, 3, 2),
            group(WEB, 3, 6, 1, 2),
        ] }),
        "no commits list, no signals, no resolved"
    );

    // month: the same month in two repositories is one group. Commits descending,
    // then key ascending.
    assert_eq!(
        groups(&mut ctx, "month", json!({}))["groups"],
        json!([
            group("2024-02", 4, 11, 2, 1),
            group("2024-01", 3, 11, 1, 2),
            group("2024-03", 2, 2, 1, 2),
        ])
    );
    // author: after mailmap, and one person across repositories is one group.
    assert_eq!(
        groups(&mut ctx, "author", json!({}))["groups"],
        json!([group(ada, 7, 22, 3, 1), group(grace, 2, 2, 1, 1)])
    );
    // kind: unknown is a group of its own, and the signals say how little is known.
    let by_kind = groups(&mut ctx, "kind", json!({}));
    assert_eq!(
        by_kind["groups"],
        json!([
            group("unknown", 6, 16, 2, 2),
            group("ai", 2, 7, 1, 1),
            group("human", 1, 1, 1, 1),
        ])
    );
    assert_eq!(
        by_kind["signals"],
        json!({ "commits": 9, "with_signal": 3 })
    );
    // path: each changed file, named with its repository.
    let in_payments = |path: &str| format!("{PAYMENTS}/{path}");
    assert_eq!(
        groups(&mut ctx, "path", json!({}))["groups"],
        json!([
            group(&in_payments("src/price.rs"), 3, 9, 2, 2),
            group(&format!("{WEB}/index.html"), 3, 3, 1, 2),
            group(&in_payments("src/round.rs"), 2, 4, 1, 1),
            group(&in_payments(".mailmap"), 1, 1, 0, 1),
            group(&in_payments("README.md"), 1, 1, 0, 1),
            group(&in_payments("src/discount.rs"), 1, 3, 0, 1),
            group(&format!("{WEB}/src/app.js"), 1, 3, 0, 1),
        ])
    );

    // Narrowed by repository, path and range.
    assert_eq!(
        groups(&mut ctx, "repo", json!({ "repo": [WEB] }))["groups"],
        json!([group(WEB, 3, 6, 1, 2)])
    );
    assert_eq!(
        groups(&mut ctx, "repo", json!({ "path": "src" }))["groups"],
        json!([group(PAYMENTS, 6, 16, 3, 2), group(WEB, 1, 3, 0, 1)]),
        "only the lines under the path are counted"
    );
    let february = groups(
        &mut ctx,
        "month",
        json!({ "since": "2024-02-01", "until": "2024-02-29" }),
    );
    assert_eq!(february["groups"], json!([group("2024-02", 4, 11, 2, 1)]));
    assert_eq!(february["resolved"].as_array().unwrap().len(), 4);
    assert_eq!(
        groups(&mut ctx, "month", json!({ "until": "2023-06-01" })),
        json!({ "more": false, "groups": [] })
    );
    assert_eq!(
        groups(&mut ctx, "kind", json!({ "until": "2023-06-01" })),
        json!({ "more": false, "groups": [], "signals": { "commits": 0, "with_signal": 0 } })
    );

    // Off the chain the merge is left out and the branch's commits count themselves.
    let all = groups(&mut ctx, "kind", json!({ "first_parent": false }));
    assert_eq!(
        all["groups"],
        json!([
            group("unknown", 6, 16, 2, 2),
            group("ai", 3, 8, 2, 1),
            group("human", 1, 1, 1, 1),
        ])
    );
    assert_eq!(all["signals"], json!({ "commits": 10, "with_signal": 4 }));
    assert_eq!(
        groups(
            &mut ctx,
            "author",
            json!({ "first_parent": false, "repo": [PAYMENTS] })
        )["groups"],
        json!([group(ada, 5, 15, 3, 1), group(grace, 2, 4, 1, 1)])
    );

    // An author filter narrows the groups; the signals still count the whole range.
    let assisted = groups(&mut ctx, "repo", json!({ "author": { "kind": "ai" } }));
    assert_eq!(
        assisted["groups"],
        json!([group(PAYMENTS, 1, 3, 0, 1), group(WEB, 1, 4, 1, 1)])
    );
    assert_eq!(
        assisted["signals"],
        json!({ "commits": 9, "with_signal": 3 })
    );
    let by_grace = groups(&mut ctx, "month", json!({ "author": { "person": grace } }));
    assert_eq!(
        by_grace["groups"],
        json!([group("2024-01", 1, 1, 1, 1), group("2024-03", 1, 1, 0, 1)]),
        "a group key of author is a person the filter takes"
    );

    // Paging: groups in the same order, page after page, with the signals on each.
    for limit in [1, 2, 3, 7] {
        let all = pages(
            &mut ctx,
            &json!({ "op": "activity", "group_by": "path", "limit": limit }),
        );
        let got: Vec<Value> = all
            .iter()
            .flat_map(|page| page["groups"].as_array().unwrap().clone())
            .collect();
        assert_eq!(
            json!(got),
            groups(&mut ctx, "path", json!({}))["groups"],
            "limit {limit}"
        );
        assert_eq!(all.len(), 7usize.div_ceil(limit), "limit {limit}");
    }
    let kinds = pages(
        &mut ctx,
        &json!({ "op": "activity", "group_by": "kind", "limit": 1 }),
    );
    assert_eq!(kinds.len(), 3);
    for page in &kinds {
        assert_eq!(page["signals"], json!({ "commits": 9, "with_signal": 3 }));
    }

    // group_by is required here and belongs nowhere else; symbol belongs to log.
    assert_eq!(field(&mut ctx, json!({ "op": "activity" })), "group_by");
    assert_eq!(
        field(&mut ctx, json!({ "op": "log", "group_by": "month" })),
        "group_by"
    );
    assert_eq!(
        field(&mut ctx, json!({ "op": "activity", "group_by": "lang" })),
        "group_by"
    );
    assert_eq!(
        field(
            &mut ctx,
            json!({ "op": "activity", "group_by": "month", "symbol": "price", "path": "src" })
        ),
        "symbol"
    );
}

// ---------------------------------------------------------------------------
// Errors
// ---------------------------------------------------------------------------

#[test]
fn a_repository_that_is_not_indexed_is_an_error_and_never_a_shorter_answer() {
    let tmp = tempfile::tempdir().unwrap();
    let mut payments = TestRepo::init(tmp.path().join("upstream/payments"));
    payments.write("a.txt", "a\n");
    payments.commit("Add a");
    let mut web = TestRepo::init(tmp.path().join("upstream/web"));
    web.write("b.txt", "b\n");
    web.commit("Add b");
    // A third repository whose upstream does not exist: it never gets a mirror.
    let config = format!(
        "{CONFIG_HEAD}\
         \n[[repo]]\nurl = {:?}\nid = {PAYMENTS:?}\n\
         \n[[repo]]\nurl = {:?}\nid = {WEB:?}\n\
         \n[[repo]]\nurl = {:?}\nid = \"example.test/acme/gone\"\n",
        payments.url(),
        web.url(),
        tmp.path().join("upstream/gone").to_string_lossy(),
    );
    let t = TestRoot::with_config(tmp.path().join("root"), &config);
    let mut ctx = session(&t);

    // Before the first sync nothing is indexed.
    let none = err(&mut ctx, json!({ "op": "log" }));
    assert_eq!(none.code(), "not_indexed", "{none}");
    assert!(
        none.to_string()
            .contains("3 of the 3 selected repositories are not indexed yet"),
        "{none}"
    );
    let one = err(&mut ctx, json!({ "op": "log", "repo": [PAYMENTS] }));
    assert_eq!(one.code(), "not_indexed");
    assert!(one.to_string().contains(PAYMENTS), "{one}");
    assert_eq!(
        code(
            &mut ctx,
            json!({ "op": "blame", "repo": [WEB], "path": "b.txt" })
        ),
        "not_indexed"
    );
    assert!(
        ctx.read_set.tools.is_empty(),
        "a failed call serves nothing"
    );

    // After a sync two are; the third still makes a call over all of them fail, by
    // name, while a call that leaves it out answers.
    {
        let lease = t.lease();
        let report = sync_all(&t.root, &lease, &SyncOptions::default()).unwrap();
        assert!(!report.ok(), "the third repository cannot be fetched");
    }
    for args in [
        json!({ "op": "log" }),
        json!({ "op": "pickaxe", "query": "a" }),
        json!({ "op": "activity", "group_by": "repo" }),
        json!({ "op": "log", "repo": ["example.test/acme/*"] }),
    ] {
        let gone = err(&mut ctx, args.clone());
        assert_eq!(gone.code(), "not_indexed", "{args}");
        assert!(
            gone.to_string().contains("example.test/acme/gone"),
            "{gone}"
        );
    }
    let two = ok(&mut ctx, json!({ "op": "log", "repo": [PAYMENTS, WEB] }));
    assert_eq!(served(&two), hexes(&[payments.head(), web.head()]));

    // A repository id the config does not list is not_found, also beside one it does.
    assert_eq!(
        code(
            &mut ctx,
            json!({ "op": "log", "repo": [PAYMENTS, "example.test/acme/paymnets"] })
        ),
        "not_found"
    );
    // What the schema refuses never reaches the tool.
    assert_eq!(field(&mut ctx, json!({})), "op");
    assert_eq!(field(&mut ctx, json!({ "op": "diff" })), "op");
    assert_eq!(field(&mut ctx, json!({ "op": "log", "limit": 0 })), "limit");
    assert_eq!(
        field(&mut ctx, json!({ "op": "log", "limit": 201 })),
        "limit"
    );
    assert_eq!(
        field(&mut ctx, json!({ "op": "log", "as_of": "main" })),
        "as_of"
    );
    assert_eq!(field(&mut ctx, json!({ "op": "log", "repo": [] })), "repo");
    assert_eq!(
        field(&mut ctx, json!({ "op": "log", "verbosity": "full" })),
        "verbosity"
    );
}

// ---------------------------------------------------------------------------
// Rebuild equality and the read-set
// ---------------------------------------------------------------------------

/// The standing test (KICKOFF.md rule 8): delete the index, rebuild, and get the same
/// answers, byte for byte, cursors included.
#[test]
fn answers_are_identical_after_the_index_is_deleted_and_rebuilt() {
    let r = rich();
    let p = &r.p;
    let calls: Vec<Value> = vec![
        json!({ "op": "log" }),
        json!({ "op": "log", "verbosity": "detailed" }),
        json!({ "op": "log", "limit": 2 }),
        json!({ "op": "log", "first_parent": false, "verbosity": "detailed", "limit": 4 }),
        json!({ "op": "log", "path": "src", "since": "2024-01-08", "until": "2024-02-29" }),
        json!({ "op": "log", "repo": [PAYMENTS], "path": "src/price.rs", "symbol": "tax",
                "verbosity": "detailed" }),
        json!({ "op": "log", "author": { "kind": "ai" }, "verbosity": "detailed" }),
        json!({ "op": "log", "author": { "person": "Grace Fixture" }, "limit": 1 }),
        json!({ "op": "log", "repo": [PAYMENTS], "since": hex(&p[1]), "until": hex(&r.f[1]) }),
        json!({ "op": "blame", "repo": [PAYMENTS], "path": "src/price.rs" }),
        json!({ "op": "blame", "repo": [PAYMENTS], "path": "src/price.rs", "lines": [2, 6],
                "until": "2024-02-13", "verbosity": "detailed", "limit": 2 }),
        json!({ "op": "pickaxe", "query": MARKER }),
        json!({ "op": "pickaxe", "query": r"^\s+\d+$", "mode": "regex", "first_parent": false,
                "verbosity": "detailed", "limit": 2 }),
        json!({ "op": "pickaxe", "query": MARKER, "author": { "agent": "codex" }, "path": "src" }),
        json!({ "op": "activity", "group_by": "repo" }),
        json!({ "op": "activity", "group_by": "path", "limit": 3 }),
        json!({ "op": "activity", "group_by": "author", "first_parent": false }),
        json!({ "op": "activity", "group_by": "month", "since": "2024-01-08" }),
        json!({ "op": "activity", "group_by": "kind", "verbosity": "detailed", "limit": 1 }),
    ];
    // Every page of every call, as the text a client receives.
    let answers = |ctx: &mut Ctx| -> Vec<String> {
        let mut out = Vec::new();
        for args in &calls {
            for page in pages(ctx, args) {
                out.push(serde_json::to_string(&page).unwrap());
            }
        }
        out
    };

    let mut ctx = session(&r.t);
    let before = answers(&mut ctx);
    assert!(before.len() > calls.len(), "some calls were paged");

    std::fs::remove_dir_all(r.t.root.index_dir()).unwrap();
    assert_eq!(code(&mut ctx, json!({ "op": "log" })), "not_indexed");
    sync(&r.t);
    // The session that was open across the rebuild, and a new one.
    assert_eq!(answers(&mut ctx), before);
    assert_eq!(answers(&mut session(&r.t)), before);
}

#[test]
fn the_read_set_holds_every_commit_the_tool_served() {
    let r = rich();
    let mut ctx = session(&r.t);
    let p = &r.p;
    let anchor = |repo: &str, oid: &Oid| format!("code://{repo}@{}", hex(oid));

    let log = ok(
        &mut ctx,
        json!({ "op": "log", "repo": [PAYMENTS], "path": "src/price.rs" }),
    );
    // What the collector finds in the response is what the session recorded.
    let found = readset::collect(&log);
    assert_eq!(found.commits.iter().cloned().collect::<Vec<_>>(), {
        let mut expected: Vec<String> = [p[3], p[1], p[0]]
            .iter()
            .map(|oid| anchor(PAYMENTS, oid))
            .collect();
        expected.sort();
        expected
    });
    assert!(found.code.is_empty() && found.notes.is_empty());
    assert_eq!(ctx.read_set.commits.len(), 3);
    assert_eq!(ctx.read_set.tools.get("history"), Some(&1));

    // Blame serves the commit of each span; a commit served before is not added twice.
    ok(
        &mut ctx,
        json!({ "op": "blame", "repo": [PAYMENTS], "path": "src/round.rs", "verbosity": "detailed" }),
    );
    assert_eq!(ctx.read_set.commits.len(), 5);
    assert!(ctx.read_set.commits.contains(&anchor(PAYMENTS, &p[4])));
    assert!(ctx.read_set.commits.contains(&anchor(PAYMENTS, &p[2])));
    // Pickaxe in the other repository.
    ok(
        &mut ctx,
        json!({ "op": "pickaxe", "query": MARKER, "repo": [WEB] }),
    );
    assert!(ctx.read_set.commits.contains(&anchor(WEB, &r.w[1])));
    assert_eq!(ctx.read_set.commits.len(), 6);
    // Activity serves counts, and `resolved` entries are not locations.
    let counted = ok(
        &mut ctx,
        json!({ "op": "activity", "group_by": "repo", "since": "2024-02-01", "until": "2024-02-29" }),
    );
    assert_eq!(counted["resolved"].as_array().unwrap().len(), 4);
    assert_eq!(readset::collect(&counted), readset::Served::default());
    assert_eq!(ctx.read_set.commits.len(), 6);
    assert!(ctx.read_set.code.is_empty() && ctx.read_set.notes.is_empty());

    // A failed call serves nothing and is not counted.
    err(
        &mut ctx,
        json!({ "op": "log", "repo": [PAYMENTS], "ref": "side" }),
    );
    assert_eq!(ctx.read_set.tools.get("history"), Some(&4));
    assert_eq!(ctx.read_set.tools.len(), 1);
}
