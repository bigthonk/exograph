//! The `read` tool through `mcp::call_tool`, on a root built for it: every target, every
//! parameter, both verbosity levels, continuing with `next` to the end, each error code
//! the tool can give, what `resolved` lists, what the read-set records, and that the
//! answers are the same after the index is deleted and built again.
//!
//! `read` takes no cursor: a cut answer carries `next`, a span of lines, and the commit
//! it was read at is in `loc`. So there is no `cursor_expired` to test; what happens
//! when a head moves between two calls is tested instead.

use exograph::Error;
use exograph::git::testkit::{BASE_TIME, TestRepo};
use exograph::mcp::types::{Loc, ReadResult};
use exograph::mcp::{Ctx, call_tool};
use exograph::store::testkit::{self, CONFIG_HEAD, PRINCIPAL, TestRoot, wait_for_lease};
use exograph::store::{SyncOptions, sync_all};
use exograph::util::{Oid, note_checksum};
use serde_json::{Value, json};

const PAYMENTS: &str = "example.test/acme/payments";
const DAY: i64 = 86_400;

const PRICE_V1: &str = "//! Prices.

pub struct Client {
    base: u32,
}

impl Client {
    pub fn new(base: u32) -> Client {
        Client { base }
    }

    /// The price of some units.
    pub fn price(&self, units: u32) -> u32 {
        let total = self.base * units;
        round(total)
    }
}

pub struct Quote;

impl Quote {
    pub fn new() -> Quote {
        Quote
    }
}

fn round(value: u32) -> u32 {
    value / 10 * 10
}
";

const README: &str = "# Payments\n\nThe payments service.\n";
const README_RELEASE: &str = "# Payments 1.0\n\nThe payments service, released.\n";
const SIDE: &str = "fn side() -> u32 {\n    7\n}\n";

fn price_v2() -> String {
    PRICE_V1.replace("self.base * units;", "self.base * units + 1;")
}

/// Thirty numbered lines, the last one without a line end.
fn long_text() -> String {
    let lines: Vec<String> = (1..=30).map(|n| format!("line {n}")).collect();
    lines.join("\n")
}

/// The lines `first..=last` of `text`, with their line ends.
fn lines_of(text: &str, first: usize, last: usize) -> String {
    text.split_inclusive('\n')
        .skip(first - 1)
        .take(last + 1 - first)
        .collect()
}

struct Fixture {
    _tmp: tempfile::TempDir,
    repo: TestRepo,
    t: TestRoot,
    /// The first commit of `main`, tagged `v1`.
    c1: Oid,
    /// The head of `main` when the fixture is built.
    c2: Oid,
    /// The head of `release`, the second tracked ref.
    release: Oid,
    /// The head of `side`, which no tracked ref reaches.
    side: Oid,
}

/// The note that anchors into the repository, pinned at the first commit.
fn pricing_note(c1: &Oid) -> String {
    format!(
        "---\ntitle: Pricing\ntype: project\n---\n# Pricing\n\n## Observations\n\n\
         - [decision] Prices go through code://{PAYMENTS}/src/price.rs#Client.price@{c1} #inferred (by:alex 2026-11-30) src:[[Pricing review]] @m4 (2026-11-28)\n\
         - [fact] Rounding is to ten code://{PAYMENTS}/src/price.rs#round@{c1} #stated (by:alex 2026-12-01) (unsourced - owner fiat, review 2026-12-01) (2026-12-01)\n\
         - [fact] The client holds a base code://{PAYMENTS}/src/price.rs#L3-L5@{c1} #stated (by:alex 2026-12-01) (unsourced - owner fiat, review 2026-12-01) (2026-12-01)\n\
         - [fact] The readme names the service code://{PAYMENTS}/README.md@{c1} #stated (by:alex 2026-12-01) (unsourced - owner fiat, review 2026-12-01) (2026-12-01)\n\
         - [note] Read as a whole at code://{PAYMENTS}@{c1} (by:claude 2026-10-01)\n\
         - [idea] Claims may call it code://example.test/acme/claims/src/intake.rs@0123456789abcdef0123456789abcdef01234567 #hunch (by:claude 2026-10-02) (2026-10-02)\n\
         \n## Relations\n\n- depends_on [[Claims Intake]]\n"
    )
}

/// Line numbers of the observations of [`pricing_note`].
const LINE_PRICE: u32 = 9;
const LINE_ROUND: u32 = 10;
const LINE_SPAN: u32 = 11;
const LINE_README: u32 = 12;
const LINE_UNKNOWN_REPO: u32 = 14;
const NOTE_LINES: u32 = 18;

const SOURCE_NOTE: &str = "---\ntitle: Pricing review\ntype: meeting\n---\n# Pricing review\n\nm4 Alex: every price lookup goes through the client.\n";

/// A repository with two tracked refs, a tag, a branch nothing tracks, and files that
/// are binary, not UTF-8 and empty; and a vault that anchors into it, `person/alex`,
/// the vault of the root's one person. Not synced yet.
///
/// ```text
/// c1 (v1) ---------------- c2          main (HEAD, tracked)
///   \--- release                       release (tracked)
///    \-- side                          side (in the mirror, not tracked)
/// ```
fn fixture() -> Fixture {
    let tmp = tempfile::tempdir().unwrap();
    let mut repo = TestRepo::init(tmp.path().join("upstream"));
    repo.set_time(BASE_TIME);
    repo.write("src/price.rs", PRICE_V1);
    repo.write("README.md", README);
    repo.write("long.txt", long_text());
    let c1 = repo.commit("Add the price client");
    repo.tag("v1", None);

    repo.branch("release");
    repo.checkout("release");
    repo.set_time(BASE_TIME + DAY);
    repo.write("README.md", README_RELEASE);
    let release = repo.commit("Release 1.0");

    repo.checkout("main");
    repo.branch("side");
    repo.checkout("side");
    repo.set_time(BASE_TIME + DAY + 3_600);
    repo.write("src/side.rs", SIDE);
    let side = repo.commit("Try a side idea");

    repo.checkout("main");
    repo.set_time(BASE_TIME + 2 * DAY);
    repo.write("src/price.rs", price_v2());
    repo.write("data/logo.bin", b"\x89PNG\r\n\x1a\n\0\0\0\rIHDR\0\0");
    repo.write("data/latin1.txt", b"caf\xe9 au lait\n");
    repo.write("empty.txt", "");
    let c2 = repo.commit(
        "Add one to every price\n\nThe base price was one short.\n\nCo-Authored-By: Bot <bot@example.test>",
    );

    let config = format!(
        "{CONFIG_HEAD}\n[[repo]]\nurl = {:?}\nid = {PAYMENTS:?}\nrefs = [\"HEAD\", \"refs/heads/release\"]\n\n\
         [[repo]]\nurl = \"https://example.test/acme/unfetched.git\"\nid = \"example.test/acme/unfetched\"\n",
        repo.url()
    );
    let t = TestRoot::with_config(tmp.path().join("root"), &config)
        .in_vault(&format!("person/{PRINCIPAL}"));
    t.write_note("projects/pricing.md", &pricing_note(&c1));
    t.write_note("sources/reviews/pricing-review.md", SOURCE_NOTE);
    t.write_note("a/dup.md", "---\ntitle: Dup\n---\n# Dup\n\nThe first.\n");
    t.write_note("b/dup.md", "---\ntitle: Dup\n---\n# Dup\n\nThe second.\n");
    Fixture {
        _tmp: tmp,
        repo,
        t,
        c1,
        c2,
        release,
        side,
    }
}

/// Indexes what the mirrors hold. The one repository of the fixture that has no
/// upstream fails to clone, which is what it is there for.
fn sync(t: &TestRoot) {
    let lease = wait_for_lease(&t.root);
    let report = sync_all(&t.root, &lease, &SyncOptions::default()).unwrap();
    let failed: Vec<&str> = report
        .repos
        .iter()
        .filter(|r| r.error.is_some())
        .map(|r| r.repo_id.as_str())
        .collect();
    assert_eq!(failed, ["example.test/acme/unfetched"], "{report:#?}");
}

fn synced() -> Fixture {
    let f = fixture();
    sync(&f.t);
    f
}

/// A session of the root's one person, which only reads here: code, and the notes of
/// `person/alex`. A session without a caller would read code and no note.
fn session(t: &TestRoot) -> Ctx {
    let ctx = testkit::open(t.root.clone(), Some(PRINCIPAL.to_string()), false).unwrap();
    assert!(ctx.caller.is_some(), "the config lists the person");
    ctx
}

/// Calls `read` and checks what holds for every answer: it is a [`ReadResult`] and
/// nothing else, and the fields under `// detailed` are there only when asked for.
fn read(ctx: &mut Ctx, args: Value) -> Value {
    let answer = match call_tool(ctx, "read", &args) {
        Ok(answer) => answer,
        Err(e) => panic!("read {args} failed: {} {e}", e.code()),
    };
    let typed: ReadResult = serde_json::from_value(answer.clone())
        .unwrap_or_else(|e| panic!("read {args} is not a ReadResult: {e}\n{answer:#}"));
    assert_eq!(
        serde_json::to_value(&typed).unwrap(),
        answer,
        "read {args}: the answer holds more than a ReadResult"
    );
    let detailed = args["verbosity"] == "detailed";
    if !detailed {
        for key in ["outline", "cited_by", "lines", "commit"] {
            assert!(answer.get(key).is_none(), "read {args}: {key} at concise");
        }
    }
    // A span to go on with is only ever given beside the flag that says there is more.
    if typed.next.is_some() {
        assert!(typed.truncated, "read {args}: next without truncated");
    }
    assert_no_ids(&answer, &args);
    answer
}

/// Contract rule 3: an answer holds no integer id and no state value. Every number in
/// a `read` answer is a line number or a count under one of a few known keys, and no
/// key names a row id or a time the index was written.
fn assert_no_ids(answer: &Value, args: &Value) {
    fn walk(value: &Value, key: &str, args: &Value) {
        match value {
            Value::Object(map) => {
                for (key, value) in map {
                    assert!(
                        !["rowid", "ref_id", "note_id", "blob_id", "indexed_at"]
                            .contains(&key.as_str()),
                        "read {args}: key {key}"
                    );
                    walk(value, key, args);
                }
            }
            Value::Array(items) => items.iter().for_each(|item| walk(item, key, args)),
            Value::Number(_) => assert!(
                ["lines", "next", "line", "added", "deleted", "tier", "refs"].contains(&key),
                "read {args}: a number under {key}"
            ),
            _ => {}
        }
    }
    walk(answer, "", args);
}

fn read_err(ctx: &mut Ctx, args: Value) -> Error {
    match call_tool(ctx, "read", &args) {
        Ok(answer) => panic!("read {args} was answered: {answer:#}"),
        Err(e) => e,
    }
}

fn code_of(ctx: &mut Ctx, args: Value) -> &'static str {
    read_err(ctx, args).code()
}

fn field_of(ctx: &mut Ctx, args: Value) -> String {
    let e = read_err(ctx, args);
    assert_eq!(e.code(), "invalid_argument", "{e}");
    e.to_json()["error"]["field"].as_str().unwrap().to_string()
}

fn anchor(rest: &str, commit: &Oid) -> String {
    format!("code://{PAYMENTS}{rest}@{commit}")
}

fn resolved(input: &str, as_: &str, ref_: &str, commit: &Oid, time: &str) -> Value {
    json!({"input": input, "as": as_, "repo": PAYMENTS, "ref": ref_,
           "commit": commit.to_hex(), "commit_time": time})
}

const MAIN: &str = "refs/heads/main";
const T_C1: &str = "2023-11-14T22:13:20Z";
const T_RELEASE: &str = "2023-11-15T22:13:20Z";
const T_C2: &str = "2023-11-16T22:13:20Z";

// ---------------------------------------------------------------------------
// repo + path
// ---------------------------------------------------------------------------

#[test]
fn a_file_is_read_whole_at_the_indexed_head() {
    let f = synced();
    let mut ctx = session(&f.t);
    let answer = read(&mut ctx, json!({"repo": PAYMENTS, "path": "src/price.rs"}));
    assert_eq!(
        answer,
        json!({
            "loc": {"repo": PAYMENTS, "path": "src/price.rs", "commit": f.c2.to_hex()},
            "text": price_v2(),
            "truncated": false
        }),
        "no span, no resolved, nothing detailed"
    );
    // Odd spellings of the path name the same file, and the answer spells it plainly.
    let odd = read(
        &mut ctx,
        json!({"repo": PAYMENTS, "path": "/src//price.rs"}),
    );
    assert_eq!(odd, answer);

    // A file whose last line has no line end comes back as it is.
    let long = read(&mut ctx, json!({"repo": PAYMENTS, "path": "long.txt"}));
    assert_eq!(long["text"], long_text());
    assert!(!long_text().ends_with('\n'));

    // An empty file is an empty text, with no line to name.
    let empty = read(&mut ctx, json!({"repo": PAYMENTS, "path": "empty.txt"}));
    assert_eq!(
        empty,
        json!({
            "loc": {"repo": PAYMENTS, "path": "empty.txt", "commit": f.c2.to_hex()},
            "text": "", "truncated": false
        })
    );
    assert_eq!(
        field_of(
            &mut ctx,
            json!({"repo": PAYMENTS, "path": "empty.txt", "lines": [1, 1]})
        ),
        "lines"
    );

    // What was served is in the read-set at the granularity served: whole files.
    assert_eq!(
        ctx.read_set.code,
        [
            anchor("/src/price.rs", &f.c2),
            anchor("/long.txt", &f.c2),
            anchor("/empty.txt", &f.c2),
        ]
    );
    assert_eq!(
        ctx.read_set.tools.get("read"),
        Some(&4),
        "failures are not counted"
    );
    assert!(ctx.read_set.commits.is_empty() && ctx.read_set.notes.is_empty());
}

#[test]
fn lines_and_max_lines_cut_a_file_and_next_continues_to_the_end() {
    let f = synced();
    let mut ctx = session(&f.t);
    let text = long_text();

    let span = read(
        &mut ctx,
        json!({"repo": PAYMENTS, "path": "long.txt", "lines": [3, 5]}),
    );
    assert_eq!(span["text"], "line 3\nline 4\nline 5\n");
    assert_eq!(span["loc"]["lines"], json!([3, 5]));
    assert_eq!(
        span["truncated"], false,
        "the caller's own span is not a cut"
    );
    assert!(span.get("next").is_none());

    // A span that runs past the end is cut to the file; one that starts past it is
    // refused.
    let tail = read(
        &mut ctx,
        json!({"repo": PAYMENTS, "path": "long.txt", "lines": [29, 99]}),
    );
    assert_eq!(tail["text"], "line 29\nline 30");
    assert_eq!(tail["loc"]["lines"], json!([29, 30]));
    assert_eq!(tail["truncated"], false);
    let err = read_err(
        &mut ctx,
        json!({"repo": PAYMENTS, "path": "long.txt", "lines": [31, 40]}),
    );
    assert_eq!(err.code(), "invalid_argument");
    assert_eq!(err.to_json()["error"]["field"], "lines");
    assert!(err.to_string().contains("30 lines"), "{err}");

    // max_lines cuts, flags it, and says where to go on.
    let first = read(
        &mut ctx,
        json!({"repo": PAYMENTS, "path": "long.txt", "max_lines": 7}),
    );
    assert_eq!(first["truncated"], true);
    assert_eq!(first["next"], json!([8, 30]));
    assert_eq!(first["loc"]["lines"], json!([1, 7]));
    assert_eq!(first["text"], lines_of(&text, 1, 7));

    // Following next to the end returns every line once, in order.
    for max_lines in [1u32, 7, 29, 30, 2000] {
        let mut collected = String::new();
        let mut args = json!({"repo": PAYMENTS, "path": "long.txt", "max_lines": max_lines});
        let mut calls = 0;
        loop {
            let page = read(&mut ctx, args.clone());
            calls += 1;
            collected.push_str(page["text"].as_str().unwrap());
            assert_eq!(page["loc"]["commit"], f.c2.to_hex());
            match page.get("next") {
                Some(next) => {
                    assert_eq!(page["truncated"], true);
                    assert_eq!(next[1], 30);
                    args["lines"] = next.clone();
                }
                None => {
                    assert_eq!(page["truncated"], false);
                    break;
                }
            }
            assert!(calls <= 30, "paging does not end");
        }
        assert_eq!(collected, text, "max_lines {max_lines}");
        assert_eq!(calls, 30u32.div_ceil(max_lines), "max_lines {max_lines}");
    }
    // The schema bounds max_lines.
    assert_eq!(
        field_of(
            &mut ctx,
            json!({"repo": PAYMENTS, "path": "long.txt", "max_lines": 2001})
        ),
        "max_lines"
    );
    assert_eq!(
        field_of(
            &mut ctx,
            json!({"repo": PAYMENTS, "path": "long.txt", "lines": [5, 3]})
        ),
        "lines"
    );
    // A span is recorded as a span.
    assert!(
        ctx.read_set
            .code
            .contains(&anchor("/long.txt#L3-L5", &f.c2))
    );
    assert!(
        ctx.read_set
            .code
            .contains(&anchor("/long.txt#L1-L7", &f.c2))
    );
}

#[test]
fn a_symbol_is_read_by_name() {
    let f = synced();
    let mut ctx = session(&f.t);
    let v2 = price_v2();

    let price = read(
        &mut ctx,
        json!({"repo": PAYMENTS, "path": "src/price.rs", "symbol": "Client.price"}),
    );
    let loc = price["loc"].clone();
    assert_eq!(loc["symbol"], "Client.price");
    assert_eq!(loc["commit"], f.c2.to_hex());
    let [first, last] = [
        loc["lines"][0].as_u64().unwrap() as usize,
        loc["lines"][1].as_u64().unwrap() as usize,
    ];
    assert_eq!(last, 16, "the method ends at its closing brace");
    assert!((12..=13).contains(&first), "{first}");
    let text = price["text"].as_str().unwrap();
    assert_eq!(
        text,
        lines_of(&v2, first, last),
        "the text is the span of loc"
    );
    assert!(text.contains("pub fn price(&self, units: u32) -> u32 {"));
    assert!(
        text.contains("self.base * units + 1;"),
        "the head's version"
    );
    assert!(!text.contains("pub fn new") && !text.contains("fn round"));
    assert_eq!(price["truncated"], false);

    // Other spellings of the same symbol.
    for name in ["price", "Client::price"] {
        let same = read(
            &mut ctx,
            json!({"repo": PAYMENTS, "path": "src/price.rs", "symbol": name}),
        );
        assert_eq!(same, price, "{name}");
    }
    // A free function and a type.
    let round = read(
        &mut ctx,
        json!({"repo": PAYMENTS, "path": "src/price.rs", "symbol": "round"}),
    );
    assert_eq!(
        round["text"],
        "fn round(value: u32) -> u32 {\n    value / 10 * 10\n}\n"
    );
    assert_eq!(round["loc"]["lines"], json!([27, 29]));

    // Two symbols answer to "new": the error lists them, and either can then be read.
    let err = read_err(
        &mut ctx,
        json!({"repo": PAYMENTS, "path": "src/price.rs", "symbol": "new"}),
    );
    assert_eq!(err.code(), "ambiguous");
    let body = err.to_json();
    let candidates = body["error"]["candidates"].as_array().unwrap();
    assert_eq!(candidates.len(), 2);
    assert_eq!(candidates[0]["symbol"], "Client.new");
    assert_eq!(candidates[1]["symbol"], "Quote.new");
    for candidate in candidates {
        assert_eq!(candidate["repo"], PAYMENTS);
        assert_eq!(candidate["path"], "src/price.rs");
        assert_eq!(candidate["commit"], f.c2.to_hex());
        let one = read(
            &mut ctx,
            json!({"repo": PAYMENTS, "path": "src/price.rs", "symbol": candidate["symbol"]}),
        );
        assert_eq!(one["loc"], *candidate);
    }
    assert_eq!(
        code_of(
            &mut ctx,
            json!({"repo": PAYMENTS, "path": "src/price.rs", "symbol": "Client.refund"})
        ),
        "not_found"
    );
    // A file with no parser has no symbols, and the error says so.
    let err = read_err(
        &mut ctx,
        json!({"repo": PAYMENTS, "path": "long.txt", "symbol": "line"}),
    );
    assert_eq!(err.code(), "not_found");
    assert!(err.to_string().contains("no symbols were found"), "{err}");

    // A symbol cut by max_lines is served as the lines it is, and next finishes it.
    let head = read(
        &mut ctx,
        json!({"repo": PAYMENTS, "path": "src/price.rs", "symbol": "Client.price", "max_lines": 2}),
    );
    assert_eq!(head["truncated"], true);
    assert_eq!(head["loc"]["lines"], json!([first, first + 1]));
    assert!(
        head["loc"].get("symbol").is_none(),
        "half a symbol is a span"
    );
    assert_eq!(head["next"], json!([first + 2, last]));
    let rest = read(
        &mut ctx,
        json!({"repo": PAYMENTS, "path": "src/price.rs", "symbol": "Client.price",
               "lines": head["next"]}),
    );
    assert_eq!(rest["truncated"], false);
    assert_eq!(
        format!(
            "{}{}",
            head["text"].as_str().unwrap(),
            rest["text"].as_str().unwrap()
        ),
        text
    );
    // lines count from the top of the file, and must touch the symbol.
    assert_eq!(
        field_of(
            &mut ctx,
            json!({"repo": PAYMENTS, "path": "src/price.rs", "symbol": "Client.price", "lines": [1, 5]})
        ),
        "lines"
    );

    // The read-set holds the symbol where a whole symbol was served.
    assert!(
        ctx.read_set
            .code
            .contains(&anchor("/src/price.rs#Client.price", &f.c2))
    );
    assert!(
        ctx.read_set
            .code
            .contains(&anchor("/src/price.rs#round", &f.c2))
    );
    assert!(ctx.read_set.code.contains(&anchor(
        &format!("/src/price.rs#L{first}-L{}", first + 1),
        &f.c2
    )));
}

#[test]
fn ref_and_as_of_choose_the_commit_and_are_listed_under_resolved() {
    let mut f = synced();
    let mut ctx = session(&f.t);
    let readme = |ctx: &mut Ctx, extra: Value| {
        let mut args = json!({"repo": PAYMENTS, "path": "README.md"});
        for (key, value) in extra.as_object().unwrap() {
            args[key] = value.clone();
        }
        read(ctx, args)
    };

    // A tracked ref, by short and by full name: its indexed head.
    for name in ["release", "refs/heads/release"] {
        let answer = readme(&mut ctx, json!({"ref": name}));
        assert_eq!(answer["text"], README_RELEASE);
        assert_eq!(answer["loc"]["commit"], f.release.to_hex());
        assert_eq!(
            answer["resolved"],
            json!([resolved(
                name,
                "ref",
                "refs/heads/release",
                &f.release,
                T_RELEASE
            )])
        );
    }
    let main = readme(&mut ctx, json!({"ref": "HEAD"}));
    assert_eq!(main["text"], README);
    assert_eq!(
        main["resolved"],
        json!([resolved("HEAD", "ref", MAIN, &f.c2, T_C2)])
    );
    assert_eq!(
        code_of(
            &mut ctx,
            json!({"repo": PAYMENTS, "path": "README.md", "ref": "side"})
        ),
        "not_found",
        "side is in the mirror and is not a tracked ref"
    );

    // as_of: a date, a time, a commit, an abbreviation, a tag, a tracked ref.
    let price = |ctx: &mut Ctx, as_of: &str| {
        read(
            ctx,
            json!({"repo": PAYMENTS, "path": "src/price.rs", "as_of": as_of}),
        )
    };
    let day = price(&mut ctx, "2023-11-14");
    assert_eq!(day["text"], PRICE_V1);
    assert_eq!(day["loc"]["commit"], f.c1.to_hex());
    assert_eq!(
        day["resolved"],
        json!([resolved("2023-11-14", "date", MAIN, &f.c1, T_C1)])
    );
    let next_day = price(&mut ctx, "2023-11-15");
    assert_eq!(
        next_day["loc"]["commit"],
        f.c1.to_hex(),
        "nothing new on main that day"
    );
    let time = price(&mut ctx, "2023-11-16T23:00:00Z");
    assert_eq!(time["text"], price_v2());
    assert_eq!(
        time["resolved"],
        json!([resolved("2023-11-16T23:00:00Z", "date", MAIN, &f.c2, T_C2)])
    );
    let full = price(&mut ctx, &f.c1.to_hex());
    assert_eq!(full["text"], PRICE_V1);
    assert_eq!(
        full["resolved"],
        json!([resolved(&f.c1.to_hex(), "commit", MAIN, &f.c1, T_C1)])
    );
    let short = &f.c1.to_hex()[..9];
    let abbreviated = price(&mut ctx, short);
    assert_eq!(abbreviated["loc"], full["loc"], "loc carries the full id");
    assert_eq!(abbreviated["resolved"][0]["as"], "commit");
    assert_eq!(abbreviated["resolved"][0]["input"], short);
    let tag = price(&mut ctx, "v1");
    assert_eq!(tag["text"], PRICE_V1);
    assert_eq!(
        tag["resolved"],
        json!([resolved("v1", "ref", MAIN, &f.c1, T_C1)])
    );
    let tracked = price(&mut ctx, "release");
    assert_eq!(
        tracked["resolved"],
        json!([resolved(
            "release",
            "ref",
            "refs/heads/release",
            &f.release,
            T_RELEASE
        )])
    );
    assert_eq!(
        tracked["text"], PRICE_V1,
        "release branched before the change"
    );

    // A date resolves on the chain of the ref that was named; both are listed, the
    // When argument first.
    let both = readme(&mut ctx, json!({"ref": "release", "as_of": "2023-11-15"}));
    assert_eq!(both["text"], README_RELEASE);
    assert_eq!(
        both["resolved"],
        json!([
            resolved(
                "2023-11-15",
                "date",
                "refs/heads/release",
                &f.release,
                T_RELEASE
            ),
            resolved(
                "release",
                "ref",
                "refs/heads/release",
                &f.release,
                T_RELEASE
            ),
        ])
    );
    let before = readme(&mut ctx, json!({"ref": "release", "as_of": "2023-11-14"}));
    assert_eq!(before["text"], README);
    assert_eq!(before["loc"]["commit"], f.c1.to_hex());

    // GC-6: a commit no tracked ref reaches is in the mirror (its branch is fetched),
    // but it is not served, by id or by the name of its branch, and above all not as
    // the tracked ref. The anchor and `commit` paths are checked in their own tests.
    for input in [
        f.side.to_hex(),
        f.side.to_hex()[..9].to_string(),
        "side".to_string(),
        "refs/heads/side".to_string(),
    ] {
        for extra in [json!({}), json!({"symbol": "side"})] {
            let mut args = json!({"repo": PAYMENTS, "path": "src/side.rs", "as_of": input});
            for (key, value) in extra.as_object().unwrap() {
                args[key] = value.clone();
            }
            let err = read_err(&mut ctx, args);
            assert_eq!(err.code(), "not_found", "{input}: {err}");
            assert!(err.to_string().contains("tracked ref"), "{err}");
        }
    }

    // A commit of a tracked ref that the mirror has and the index does not yet: served
    // from git, under the tracked ref that reaches it, the call's own one first.
    let mirror = f.t.root.mirror_path(PAYMENTS);
    f.repo.checkout("release");
    f.repo.set_time(BASE_TIME + 3 * DAY);
    f.repo.write("src/side.rs", SIDE);
    let release_next = f.repo.commit("Ship the side idea");
    f.repo.checkout("main");
    f.repo.set_time(BASE_TIME + 3 * DAY);
    f.repo.write("src/side.rs", SIDE);
    let main_next = f.repo.commit("Take the side idea");
    let upstream = f.repo.url();
    for (from, to) in [
        ("main", "refs/heads/main"),
        ("release", "refs/heads/release"),
    ] {
        let status = std::process::Command::new("git")
            .arg("-C")
            .arg(&mirror)
            .args([
                "fetch",
                "--quiet",
                &upstream,
                &format!("+refs/heads/{from}:{to}"),
            ])
            .status()
            .unwrap();
        assert!(status.success());
    }
    for (commit, ref_name) in [(&main_next, MAIN), (&release_next, "refs/heads/release")] {
        let answer = read(
            &mut ctx,
            json!({"repo": PAYMENTS, "path": "src/side.rs", "as_of": commit.to_hex()}),
        );
        assert_eq!(answer["text"], SIDE);
        assert_eq!(answer["loc"]["commit"], commit.to_hex());
        assert_eq!(answer["resolved"][0]["ref"], ref_name, "{commit}");
    }
    // The side branch is still reached by neither.
    assert_eq!(
        code_of(
            &mut ctx,
            json!({"repo": PAYMENTS, "path": "src/side.rs", "as_of": f.side.to_hex()})
        ),
        "not_found"
    );

    // What cannot be resolved, and what is not there at the commit that was.
    for (as_of, code) in [
        ("2023-11-13", "not_found"),
        ("no-such-ref", "not_found"),
        ("0123456789abcdef0123456789abcdef01234567", "not_found"),
        ("abc12", "not_found"),
    ] {
        assert_eq!(
            code_of(
                &mut ctx,
                json!({"repo": PAYMENTS, "path": "README.md", "as_of": as_of})
            ),
            code,
            "{as_of}"
        );
    }
    let err = read_err(
        &mut ctx,
        json!({"repo": PAYMENTS, "path": "src/side.rs", "as_of": "v1"}),
    );
    assert_eq!(err.code(), "not_found");
    assert!(err.to_string().contains(&f.c1.to_hex()), "{err}");
    assert_eq!(
        code_of(
            &mut ctx,
            json!({"repo": PAYMENTS, "path": "data/logo.bin", "as_of": "v1"})
        ),
        "not_found",
        "the file came later"
    );

    // Every commit that was read is in the read-set under its own id.
    for commit in [&f.c1, &f.c2, &f.release, &main_next, &release_next] {
        assert!(
            ctx.read_set
                .code
                .iter()
                .any(|a| a.ends_with(&format!("@{commit}"))),
            "{commit}"
        );
    }
}

#[test]
fn what_is_not_text_or_not_there_is_an_error_that_says_so() {
    let f = synced();
    let mut ctx = session(&f.t);
    let err = read_err(&mut ctx, json!({"repo": PAYMENTS, "path": "data/logo.bin"}));
    assert_eq!(err.code(), "not_indexed");
    assert!(err.to_string().contains("binary"), "{err}");
    assert!(err.to_string().contains("data/logo.bin"), "{err}");
    let err = read_err(
        &mut ctx,
        json!({"repo": PAYMENTS, "path": "data/latin1.txt"}),
    );
    assert_eq!(err.code(), "not_indexed");
    assert!(err.to_string().contains("not UTF-8"), "{err}");
    // The same through an anchor.
    assert_eq!(
        code_of(&mut ctx, json!({"anchor": anchor("/data/logo.bin", &f.c2)})),
        "not_indexed"
    );

    for path in [
        "src",
        "src/",
        "nope.rs",
        "src/price.rs/x",
        "../exograph.toml",
        ".",
    ] {
        assert_eq!(
            code_of(&mut ctx, json!({"repo": PAYMENTS, "path": path})),
            "not_found",
            "{path}"
        );
    }
    let err = read_err(
        &mut ctx,
        json!({"repo": "example.test/acme/nope", "path": "a"}),
    );
    assert_eq!(err.code(), "not_found");
    assert!(err.to_string().contains("no such repository"), "{err}");
    // Configured, and never fetched.
    assert_eq!(
        code_of(
            &mut ctx,
            json!({"repo": "example.test/acme/unfetched", "path": "a"})
        ),
        "not_indexed"
    );
    assert_eq!(
        code_of(
            &mut ctx,
            json!({"repo": "example.test/acme/unfetched", "commit": "main"})
        ),
        "not_indexed"
    );
    assert!(ctx.read_set.tools.is_empty(), "nothing was served");
    assert!(ctx.read_set.code.is_empty());
}

// ---------------------------------------------------------------------------
// anchor
// ---------------------------------------------------------------------------

#[test]
fn an_anchor_is_read_at_its_pinned_commit() {
    let f = synced();
    let mut ctx = session(&f.t);

    // A file: the pinned version, not the head's.
    let file = read(&mut ctx, json!({"anchor": anchor("/src/price.rs", &f.c1)}));
    assert_eq!(
        file,
        json!({
            "loc": {"repo": PAYMENTS, "path": "src/price.rs", "commit": f.c1.to_hex()},
            "text": PRICE_V1, "truncated": false
        })
    );

    // A symbol.
    let symbol = read(
        &mut ctx,
        json!({"anchor": anchor("/src/price.rs#Client.price", &f.c1)}),
    );
    assert_eq!(symbol["loc"]["symbol"], "Client.price");
    assert_eq!(symbol["loc"]["commit"], f.c1.to_hex());
    let text = symbol["text"].as_str().unwrap();
    assert!(
        text.contains("let total = self.base * units;\n"),
        "the pinned version"
    );
    assert!(text.trim_end().ends_with('}'));
    // The same span as the same symbol read by repo, path and as_of.
    let by_args = read(
        &mut ctx,
        json!({"repo": PAYMENTS, "path": "src/price.rs", "symbol": "Client.price",
               "as_of": f.c1.to_hex()}),
    );
    assert_eq!(by_args["loc"], symbol["loc"]);
    assert_eq!(by_args["text"], symbol["text"]);
    assert!(
        symbol.get("resolved").is_none(),
        "an anchor has no When argument"
    );

    // A line span, one line, and a span that runs past the end.
    let span = read(
        &mut ctx,
        json!({"anchor": anchor("/src/price.rs#L3-L5", &f.c1)}),
    );
    assert_eq!(span["text"], "pub struct Client {\n    base: u32,\n}\n");
    assert_eq!(span["loc"]["lines"], json!([3, 5]));
    let line = read(&mut ctx, json!({"anchor": anchor("/long.txt#L30", &f.c1)}));
    assert_eq!(line["text"], "line 30");
    assert_eq!(line["loc"]["lines"], json!([30, 30]));
    let past = read(
        &mut ctx,
        json!({"anchor": anchor("/long.txt#L28-L99", &f.c1)}),
    );
    assert_eq!(past["loc"]["lines"], json!([28, 30]));
    assert_eq!(past["truncated"], false);

    // An abbreviated commit, as a note may write it.
    let short = format!("code://{PAYMENTS}/README.md@{}", &f.release.to_hex()[..8]);
    let abbreviated = read(&mut ctx, json!({"anchor": short}));
    assert_eq!(abbreviated["text"], README_RELEASE);
    assert_eq!(abbreviated["loc"]["commit"], f.release.to_hex());
    // GC-6: a commit nothing tracks is not served, in whole or in part.
    for rest in ["/src/side.rs#side", "/src/side.rs", ""] {
        let err = read_err(&mut ctx, json!({"anchor": anchor(rest, &f.side)}));
        assert_eq!(err.code(), "not_found", "{rest}: {err}");
    }

    // max_lines and lines apply to an anchor's span as to any other.
    let cut = read(
        &mut ctx,
        json!({"anchor": anchor("/long.txt#L11-L20", &f.c1), "max_lines": 4}),
    );
    assert_eq!(cut["loc"]["lines"], json!([11, 14]));
    assert_eq!(cut["truncated"], true);
    assert_eq!(cut["next"], json!([15, 20]));
    let rest = read(
        &mut ctx,
        json!({"anchor": anchor("/long.txt#L11-L20", &f.c1), "lines": cut["next"]}),
    );
    assert_eq!(rest["loc"]["lines"], json!([15, 20]));
    assert_eq!(rest["truncated"], false);
    assert_eq!(
        field_of(
            &mut ctx,
            json!({"anchor": anchor("/long.txt#L11-L20", &f.c1), "lines": [21, 25]})
        ),
        "lines"
    );

    // A whole commit: its diff.
    let commit = read(&mut ctx, json!({"anchor": anchor("", &f.c2)}));
    assert_eq!(
        commit["loc"],
        json!({"repo": PAYMENTS, "commit": f.c2.to_hex()})
    );
    assert!(commit["text"].as_str().unwrap().starts_with("diff --git "));
    let by_args = read(&mut ctx, json!({"repo": PAYMENTS, "commit": f.c2.to_hex()}));
    assert_eq!(by_args["text"], commit["text"]);

    // The read-set holds each anchor as it was served.
    for served in [
        anchor("/src/price.rs", &f.c1),
        anchor("/src/price.rs#Client.price", &f.c1),
        anchor("/src/price.rs#L3-L5", &f.c1),
        anchor("/long.txt#L30", &f.c1),
    ] {
        assert!(ctx.read_set.code.contains(&served), "{served}");
    }
    assert_eq!(ctx.read_set.commits, [anchor("", &f.c2)]);
}

#[test]
fn a_broken_anchor_is_refused_and_a_missing_target_is_not_found() {
    let f = synced();
    let mut ctx = session(&f.t);
    for text in [
        format!("code://{PAYMENTS}/src/price.rs"),
        format!("code://{PAYMENTS}/src/price.rs@abc"),
        format!("code://{PAYMENTS}/src/price.rs#L9-L3@{}", f.c1),
        format!("code://{PAYMENTS}/src/price.rs#L0@{}", f.c1),
        format!("code://{PAYMENTS}/src/price.rs#@{}", f.c1),
        format!("code://{PAYMENTS}//price.rs@{}", f.c1),
        format!("code://{PAYMENTS}/src/price.rs@{}).", f.c1),
        format!("code://{PAYMENTS}/src/price.rs@{} and so on", f.c1),
        "https://example.test/acme/payments".to_string(),
    ] {
        assert_eq!(
            field_of(&mut ctx, json!({"anchor": text})),
            "anchor",
            "{text}"
        );
    }
    // An anchor names its own file and commit.
    assert_eq!(
        field_of(
            &mut ctx,
            json!({"anchor": anchor("/src/price.rs", &f.c1), "as_of": "v1"})
        ),
        "as_of"
    );

    let missing = [
        format!("code://example.test/acme/claims/src/intake.rs@{}", f.c1),
        format!("code://{PAYMENTS}/src/price.rs@0123456789abcdef0123456789abcdef01234567"),
        format!("code://{PAYMENTS}@0123456789abcdef0123456789abcdef01234567"),
        anchor("/src/nope.rs", &f.c1),
        anchor("/src", &f.c1),
        anchor("/src/side.rs", &f.c1),
        anchor("/src/price.rs#Client.refund", &f.c1),
        // An anchor's fragment is a qualified name; the end of one is not enough.
        anchor("/src/price.rs#price", &f.c1),
        anchor("/long.txt#L31-L40", &f.c1),
        anchor("/empty.txt#L1", &f.c2),
    ];
    for text in missing {
        assert_eq!(
            code_of(&mut ctx, json!({"anchor": text})),
            "not_found",
            "{text}"
        );
    }
    assert_eq!(
        code_of(
            &mut ctx,
            json!({"anchor": "code://example.test/acme/unfetched/a.rs@0123456"})
        ),
        "not_indexed"
    );
    assert!(ctx.read_set.tools.is_empty());
}

// ---------------------------------------------------------------------------
// repo + commit
// ---------------------------------------------------------------------------

#[test]
fn a_commit_is_read_as_its_diff() {
    let f = synced();
    let mut ctx = session(&f.t);
    let (c1, c2) = (f.c1.to_hex(), f.c2.to_hex());

    let whole = read(&mut ctx, json!({"repo": PAYMENTS, "commit": c2}));
    assert_eq!(whole["loc"], json!({"repo": PAYMENTS, "commit": c2}));
    assert_eq!(whole["truncated"], false);
    assert_eq!(
        whole["resolved"],
        json!([resolved(&c2, "commit", MAIN, &f.c2, T_C2)])
    );
    let text = whole["text"].as_str().unwrap();
    assert!(text.contains("diff --git a/src/price.rs b/src/price.rs\n"));
    assert!(text.contains("-        let total = self.base * units;\n"));
    assert!(text.contains("+        let total = self.base * units + 1;\n"));
    assert!(
        text.contains("data/logo.bin"),
        "a binary file is named, not shown"
    );
    assert!(!text.contains("IHDR"));

    // Limited to a path, it is git's own diff of that path, byte for byte, but for the
    // function name git repeats after a hunk header (docs/ASSUMPTIONS.md, "The unified
    // diff of a commit").
    let src = read(
        &mut ctx,
        json!({"repo": PAYMENTS, "commit": c2, "path": "src"}),
    );
    let git = f.repo.git(&[
        "diff",
        "--no-renames",
        "--diff-algorithm=histogram",
        &c1,
        &c2,
        "--",
        "src",
    ]);
    assert!(git.contains("@@ -11,7 +11,7 @@ impl Client {\n"), "{git}");
    let expected = git.replace("@@ -11,7 +11,7 @@ impl Client {\n", "@@ -11,7 +11,7 @@\n");
    assert_eq!(src["text"], expected);
    assert!(text.contains(&expected), "the whole diff holds it");
    let one_file = read(
        &mut ctx,
        json!({"repo": PAYMENTS, "commit": c2, "path": "src/price.rs"}),
    );
    assert_eq!(one_file["text"], expected);
    // A path the commit did not change: an empty diff, which is the answer.
    let untouched = read(
        &mut ctx,
        json!({"repo": PAYMENTS, "commit": c2, "path": "README.md"}),
    );
    assert_eq!(untouched["text"], "");
    assert_eq!(untouched["truncated"], false);

    // A ref, a tag and an abbreviation name a commit; resolved says which.
    let by_ref = read(&mut ctx, json!({"repo": PAYMENTS, "commit": "main"}));
    assert_eq!(by_ref["text"], whole["text"]);
    assert_eq!(by_ref["loc"], whole["loc"]);
    assert_eq!(
        by_ref["resolved"],
        json!([resolved("main", "ref", MAIN, &f.c2, T_C2)])
    );
    let by_short = read(&mut ctx, json!({"repo": PAYMENTS, "commit": &c2[..7]}));
    assert_eq!(by_short["loc"], whole["loc"]);
    assert_eq!(by_short["resolved"][0]["as"], "commit");
    // The first commit is compared with the empty tree.
    let root = read(&mut ctx, json!({"repo": PAYMENTS, "commit": "v1"}));
    assert_eq!(root["loc"]["commit"], c1);
    assert_eq!(
        root["resolved"],
        json!([resolved("v1", "ref", MAIN, &f.c1, T_C1)])
    );
    let root_text = root["text"].as_str().unwrap();
    assert!(root_text.contains("new file mode 100644\n"));
    assert!(root_text.contains("+pub struct Client {\n"));
    // GC-6: a commit no tracked ref reaches is not served, by branch name or by id.
    for input in ["side".to_string(), f.side.to_hex()] {
        let err = read_err(&mut ctx, json!({"repo": PAYMENTS, "commit": input}));
        assert_eq!(err.code(), "not_found", "{input}: {err}");
    }

    // max_lines cuts the diff, and next continues it to the end.
    let total = text.lines().count() as u64;
    let mut collected = String::new();
    let mut args = json!({"repo": PAYMENTS, "commit": c2, "max_lines": 5});
    let mut calls = 0u64;
    loop {
        let page = read(&mut ctx, args.clone());
        calls += 1;
        collected.push_str(page["text"].as_str().unwrap());
        assert_eq!(page["loc"], whole["loc"]);
        match page.get("next") {
            Some(next) => {
                assert_eq!(*next, json!([calls * 5 + 1, total]));
                args["lines"] = next.clone();
            }
            None => break,
        }
        assert!(calls <= total, "paging does not end");
    }
    assert_eq!(collected, text);
    assert_eq!(calls, total.div_ceil(5));
    let middle = read(
        &mut ctx,
        json!({"repo": PAYMENTS, "commit": c2, "lines": [2, 3]}),
    );
    assert_eq!(middle["text"], lines_of(text, 2, 3));
    assert_eq!(
        field_of(
            &mut ctx,
            json!({"repo": PAYMENTS, "commit": c2, "lines": [total + 1, total + 9]})
        ),
        "lines"
    );
    assert_eq!(
        field_of(
            &mut ctx,
            json!({"repo": PAYMENTS, "commit": c2, "path": "README.md", "lines": [1, 1]})
        ),
        "lines"
    );

    // detailed adds the commit itself.
    let detailed = read(
        &mut ctx,
        json!({"repo": PAYMENTS, "commit": c2, "path": "src", "verbosity": "detailed"}),
    );
    assert_eq!(detailed["text"], expected);
    let commit = &detailed["commit"];
    assert_eq!(commit["loc"], json!({"repo": PAYMENTS, "commit": c2}));
    assert_eq!(commit["time"], T_C2);
    assert_eq!(commit["subject"], "Add one to every price");
    assert_eq!(commit["parents"], json!([c1]));
    assert!(
        commit["body"]
            .as_str()
            .unwrap()
            .starts_with("The base price was one short.")
    );
    assert_eq!(commit["author"]["email"], "ada@example.test");
    let files = commit["files"].as_array().unwrap();
    assert!(
        files.contains(&json!({"path": "src/price.rs", "status": "M", "added": 1, "deleted": 1})),
        "{files:?}"
    );
    assert!(
        files.contains(&json!({"path": "data/logo.bin", "status": "A"})),
        "{files:?}"
    );
    assert_eq!(commit["contrib"][0]["signal"], "co-authored-by");
    assert!(detailed.get("outline").is_none() && detailed.get("cited_by").is_none());
    // Nor in detail.
    assert_eq!(
        code_of(
            &mut ctx,
            json!({"repo": PAYMENTS, "commit": f.side.to_hex(), "verbosity": "detailed"})
        ),
        "not_found"
    );

    for (commit, code) in [
        ("0123456789abcdef0123456789abcdef01234567", "not_found"),
        ("no-such-branch", "not_found"),
        // A date is a When, and commit is not one.
        ("2023-11-14", "not_found"),
    ] {
        assert_eq!(
            code_of(&mut ctx, json!({"repo": PAYMENTS, "commit": commit})),
            code,
            "{commit}"
        );
    }
    assert_eq!(
        field_of(
            &mut ctx,
            json!({"repo": PAYMENTS, "commit": c2, "symbol": "round"})
        ),
        "symbol"
    );

    // Commits are recorded whole, once each.
    assert_eq!(ctx.read_set.commits, [anchor("", &f.c2), anchor("", &f.c1)]);
    assert!(ctx.read_set.code.is_empty());
}

// ---------------------------------------------------------------------------
// note
// ---------------------------------------------------------------------------

#[test]
fn a_note_is_read_by_path_or_title_with_its_drift() {
    let f = synced();
    let mut ctx = session(&f.t);
    let note = pricing_note(&f.c1);
    let checksum = note_checksum(note.as_bytes());
    assert_eq!(note.lines().count() as u32, NOTE_LINES);

    let whole = read(&mut ctx, json!({"note": "projects/pricing.md"}));
    assert_eq!(whole["text"], note);
    // A whole note is named as a whole file is: by path and checksum, without lines.
    assert_eq!(
        whole["loc"],
        json!({"vault": "person/alex", "note": "projects/pricing.md", "checksum": checksum})
    );
    let part = read(
        &mut ctx,
        json!({"note": "projects/pricing.md", "lines": [1, NOTE_LINES]}),
    );
    assert_eq!(
        part["loc"],
        json!({"vault": "person/alex", "note": "projects/pricing.md", "checksum": checksum, "lines": [1, NOTE_LINES]}),
        "a span that was asked for is named, whatever it covers"
    );
    assert_eq!(whole["truncated"], false);
    assert!(whole.get("resolved").is_none());
    // Every anchor whose target moved or cannot be found, and none that stands.
    let drift = whole["drift"].as_array().unwrap();
    let flagged: Vec<(u64, &str)> = drift
        .iter()
        .map(|d| (d["line"].as_u64().unwrap(), d["drift"].as_str().unwrap()))
        .collect();
    assert!(
        flagged.contains(&(u64::from(LINE_PRICE), "changed")),
        "{flagged:?}"
    );
    assert!(
        flagged.contains(&(u64::from(LINE_UNKNOWN_REPO), "unresolved")),
        "{flagged:?}"
    );
    assert!(flagged.iter().all(|(_, state)| *state != "none"));
    for unchanged in [LINE_ROUND, LINE_SPAN, LINE_README] {
        assert!(
            flagged
                .iter()
                .all(|(line, _)| *line != u64::from(unchanged)),
            "line {unchanged} did not drift: {flagged:?}"
        );
    }
    let changed = drift.iter().find(|d| d["line"] == LINE_PRICE).unwrap();
    assert_eq!(
        *changed,
        json!({"anchor": anchor("/src/price.rs#Client.price", &f.c1), "line": LINE_PRICE,
               "drift": "changed", "basis": "symbol", "head": f.c2.to_hex()})
    );
    assert!(
        flagged.windows(2).all(|w| w[0].0 <= w[1].0),
        "in file order"
    );

    // The other names of the same note.
    for name in ["projects/pricing", "Pricing"] {
        assert_eq!(read(&mut ctx, json!({"note": name})), whole, "{name}");
    }

    // A span, and drift only of the anchors inside it.
    let span = read(
        &mut ctx,
        json!({"note": "Pricing", "lines": [LINE_ROUND, LINE_README]}),
    );
    assert_eq!(
        span["text"],
        lines_of(&note, LINE_ROUND as usize, LINE_README as usize)
    );
    assert_eq!(span["loc"]["lines"], json!([LINE_ROUND, LINE_README]));
    assert_eq!(
        span["drift"],
        json!([]),
        "present and empty: nothing in the span drifted"
    );

    // max_lines, and next to the end.
    let mut collected = String::new();
    let mut args = json!({"note": "projects/pricing.md", "max_lines": 5});
    let mut calls = 0;
    loop {
        let page = read(&mut ctx, args.clone());
        calls += 1;
        collected.push_str(page["text"].as_str().unwrap());
        assert_eq!(page["loc"]["checksum"], checksum);
        match page.get("next") {
            Some(next) => {
                assert_eq!(page["truncated"], true);
                args["lines"] = next.clone();
            }
            None => break,
        }
        assert!(calls < 10);
    }
    assert_eq!(collected, note);
    assert_eq!(calls, NOTE_LINES.div_ceil(5));

    // A source note is text only: no drift list.
    let source = read(&mut ctx, json!({"note": "Pricing review"}));
    assert_eq!(source["text"], SOURCE_NOTE);
    assert_eq!(source["loc"]["note"], "sources/reviews/pricing-review.md");
    assert!(source.get("drift").is_none());

    // Errors.
    let err = read_err(&mut ctx, json!({"note": "Dup"}));
    assert_eq!(err.code(), "ambiguous");
    let body = err.to_json();
    let candidates: Vec<&str> = body["error"]["candidates"]
        .as_array()
        .unwrap()
        .iter()
        .map(|c| c["note"].as_str().unwrap())
        .collect();
    assert_eq!(candidates, ["a/dup.md", "b/dup.md"]);
    assert_eq!(
        read(&mut ctx, json!({"note": "a/dup.md"}))["text"],
        "---\ntitle: Dup\n---\n# Dup\n\nThe first.\n"
    );
    for name in [
        "projects/nope.md",
        "No Such Title",
        "../exograph.toml",
        ".exograph/authors/x.md",
    ] {
        assert_eq!(
            code_of(&mut ctx, json!({"note": name})),
            "not_found",
            "{name}"
        );
    }
    assert_eq!(
        field_of(
            &mut ctx,
            json!({"note": "Pricing", "lines": [NOTE_LINES + 1, NOTE_LINES + 2]})
        ),
        "lines"
    );
    assert_eq!(
        field_of(&mut ctx, json!({"note": "Pricing", "ref": "main"})),
        "ref"
    );

    // Notes are recorded by path and checksum, once each.
    let notes: Vec<(&str, &str)> = ctx
        .read_set
        .notes
        .iter()
        .map(|n| (n.path.as_str(), n.checksum.as_str()))
        .collect();
    assert_eq!(notes.len(), 3);
    assert_eq!(notes[0], ("projects/pricing.md", checksum.as_str()));
    assert_eq!(notes[1].0, "sources/reviews/pricing-review.md");
    assert_eq!(notes[2].0, "a/dup.md");
    assert!(
        ctx.read_set.code.is_empty(),
        "a drift entry is not a location served"
    );
}

#[test]
fn a_detailed_note_carries_its_observation_lines() {
    let f = synced();
    let mut ctx = session(&f.t);
    let concise = read(&mut ctx, json!({"note": "Pricing"}));
    let detailed = read(
        &mut ctx,
        json!({"note": "Pricing", "verbosity": "detailed"}),
    );
    for key in ["loc", "text", "truncated", "drift"] {
        assert_eq!(detailed[key], concise[key], "{key}");
    }
    let lines = detailed["lines"].as_array().unwrap();
    let numbers: Vec<u64> = lines
        .iter()
        .map(|l| l["loc"]["lines"][0].as_u64().unwrap())
        .collect();
    assert_eq!(
        numbers,
        [9, 10, 11, 12, 13, 14],
        "every observation, in file order"
    );
    let price = &lines[0];
    assert_eq!(price["category"], "decision");
    assert_eq!(price["provenance"], "inferred");
    assert_eq!(price["written"], "2026-11-30");
    assert_eq!(price["date"], "2026-11-28");
    assert_eq!(price["author"]["actor"], "person:alex");
    assert_eq!(
        price["sources"],
        json!([{"target": "Pricing review", "at": "m4", "resolved": true}])
    );
    assert_eq!(price["anchors"][0]["drift"], "changed");
    assert_eq!(price["loc"]["checksum"], concise["loc"]["checksum"]);
    assert_eq!(price["loc"]["line_id"].as_str().unwrap().len(), 12);
    assert_eq!(
        lines[1]["anchors"][0]["drift"], "none",
        "a line shows all its anchors"
    );
    assert!(lines[4]["provenance"].is_null(), "a line with no tag");
    assert_eq!(lines[5]["anchors"][0]["drift"], "unresolved");

    // Only the lines of the span.
    let span = read(
        &mut ctx,
        json!({"note": "Pricing", "lines": [LINE_SPAN, LINE_README], "verbosity": "detailed"}),
    );
    let numbers: Vec<u64> = span["lines"]
        .as_array()
        .unwrap()
        .iter()
        .map(|l| l["loc"]["lines"][0].as_u64().unwrap())
        .collect();
    assert_eq!(numbers, [u64::from(LINE_SPAN), u64::from(LINE_README)]);
    // A source note has no parsed lines.
    let source = read(
        &mut ctx,
        json!({"note": "Pricing review", "verbosity": "detailed"}),
    );
    assert!(source.get("lines").is_none() && source.get("drift").is_none());
}

#[test]
fn before_the_first_sync_a_note_is_read_from_its_file() {
    let f = fixture();
    let mut ctx = session(&f.t);
    let note = pricing_note(&f.c1);

    // The files are truth: text and checksum need no index.
    let whole = read(&mut ctx, json!({"note": "projects/pricing.md"}));
    assert_eq!(whole["text"], note);
    assert_eq!(whole["loc"]["checksum"], note_checksum(note.as_bytes()));
    // Nothing is mirrored yet, and the drift flags say so instead of guessing.
    let drift = whole["drift"].as_array().unwrap();
    assert_eq!(drift.len(), 6);
    assert!(
        drift.iter().all(|d| d["drift"] == "unresolved"),
        "{drift:?}"
    );
    let span = read(
        &mut ctx,
        json!({"note": "projects/pricing", "lines": [5, 5]}),
    );
    assert_eq!(span["text"], "# Pricing\n");

    // What only the index knows is not made up.
    let err = read_err(&mut ctx, json!({"note": "Pricing"}));
    assert_eq!(err.code(), "not_indexed");
    assert!(err.to_string().contains("title"), "{err}");
    let err = read_err(
        &mut ctx,
        json!({"note": "projects/pricing.md", "verbosity": "detailed"}),
    );
    assert_eq!(err.code(), "not_indexed");
    assert!(err.to_string().contains("concise"), "{err}");
    assert_eq!(
        code_of(&mut ctx, json!({"note": "projects/nope.md"})),
        "not_found"
    );
    // And code is not indexed at all.
    assert_eq!(
        code_of(&mut ctx, json!({"repo": PAYMENTS, "path": "README.md"})),
        "not_indexed"
    );

    // Once synced, the same session answers with the index.
    sync(&f.t);
    let by_title = read(&mut ctx, json!({"note": "Pricing"}));
    assert_eq!(by_title["text"], note);
    assert_eq!(by_title["loc"], whole["loc"]);
    assert_ne!(by_title["drift"], whole["drift"]);
}

// ---------------------------------------------------------------------------
// detailed code
// ---------------------------------------------------------------------------

fn names(outline: &Value) -> Vec<&str> {
    outline
        .as_array()
        .unwrap()
        .iter()
        .map(|s| s["loc"]["symbol"].as_str().unwrap())
        .collect()
}

fn cited_lines(answer: &Value) -> Vec<u64> {
    answer["cited_by"]
        .as_array()
        .unwrap()
        .iter()
        .map(|loc| {
            assert_eq!(loc["note"], "projects/pricing.md");
            assert_eq!(loc["lines"][0], loc["lines"][1]);
            assert_eq!(loc["line_id"].as_str().unwrap().len(), 12);
            loc["lines"][0].as_u64().unwrap()
        })
        .collect()
}

#[test]
fn detailed_code_adds_the_outline_and_the_lines_that_cite_the_span() {
    let f = synced();
    let mut ctx = session(&f.t);
    let (price, round, span, readme) = (
        u64::from(LINE_PRICE),
        u64::from(LINE_ROUND),
        u64::from(LINE_SPAN),
        u64::from(LINE_README),
    );

    let concise = read(&mut ctx, json!({"repo": PAYMENTS, "path": "src/price.rs"}));
    let whole = read(
        &mut ctx,
        json!({"repo": PAYMENTS, "path": "src/price.rs", "verbosity": "detailed"}),
    );
    for key in ["loc", "text", "truncated"] {
        assert_eq!(whole[key], concise[key], "{key}");
    }
    assert!(whole.get("drift").is_none() && whole.get("lines").is_none());
    assert_eq!(
        names(&whole["outline"]),
        [
            "Client",
            "Client.base",
            "Client.new",
            "Client.price",
            "Quote",
            "Quote.new",
            "round"
        ],
        "file order"
    );
    let outline = whole["outline"].as_array().unwrap();
    let by_name = |name: &str| outline.iter().find(|s| s["loc"]["symbol"] == name).unwrap();
    let price_sym = by_name("Client.price");
    assert_eq!(price_sym["kind"], "method");
    assert_eq!(price_sym["name"], "price");
    assert_eq!(price_sym["parent"], "Client");
    assert_eq!(price_sym["loc"]["commit"], f.c2.to_hex());
    assert!(
        price_sym["signature"]
            .as_str()
            .unwrap()
            .contains("fn price(&self, units: u32) -> u32"),
        "{price_sym}"
    );
    assert_eq!(by_name("round")["refs"], 1, "price calls round");
    assert_eq!(by_name("round")["loc"]["lines"], json!([27, 29]));
    // Every line that anchors into the file, by symbol, by span and by file. The line
    // that anchors the whole commit, and the one into the readme, are not among them.
    assert_eq!(cited_lines(&whole), [price, round, span]);
    assert_eq!(
        whole["cited_by"][0]["checksum"],
        note_checksum(pricing_note(&f.c1).as_bytes())
    );

    // A symbol: what overlaps it, and what points into it.
    let symbol = read(
        &mut ctx,
        json!({"repo": PAYMENTS, "path": "src/price.rs", "symbol": "Client.price",
               "verbosity": "detailed"}),
    );
    assert_eq!(names(&symbol["outline"]), ["Client.price"]);
    assert_eq!(cited_lines(&symbol), [price]);
    // Lines 1 to 5: the struct and its field, and the line-span anchor.
    let top = read(
        &mut ctx,
        json!({"repo": PAYMENTS, "path": "src/price.rs", "lines": [1, 5], "verbosity": "detailed"}),
    );
    assert_eq!(names(&top["outline"]), ["Client", "Client.base"]);
    assert_eq!(cited_lines(&top), [span]);
    let bottom = read(
        &mut ctx,
        json!({"repo": PAYMENTS, "path": "src/price.rs", "lines": [26, 29], "verbosity": "detailed"}),
    );
    assert_eq!(names(&bottom["outline"]), ["round"]);
    assert_eq!(cited_lines(&bottom), [round]);
    // Between symbols and anchors: both lists are there, and empty.
    let gap = read(
        &mut ctx,
        json!({"repo": PAYMENTS, "path": "src/price.rs", "lines": [18, 18], "verbosity": "detailed"}),
    );
    assert_eq!(gap["outline"], json!([]));
    assert_eq!(gap["cited_by"], json!([]));

    // A file with no parser: an anchor to the file itself still cites it.
    let readme_read = read(
        &mut ctx,
        json!({"repo": PAYMENTS, "path": "README.md", "lines": [1, 1], "verbosity": "detailed"}),
    );
    assert_eq!(readme_read["outline"], json!([]));
    assert_eq!(cited_lines(&readme_read), [readme]);
    let long = read(
        &mut ctx,
        json!({"repo": PAYMENTS, "path": "long.txt", "verbosity": "detailed"}),
    );
    assert_eq!(
        (long["outline"].clone(), long["cited_by"].clone()),
        (json!([]), json!([]))
    );

    // At a commit that is not an indexed head the symbols are parsed on the spot: the
    // same symbols at the same lines, without the reference count only the index has.
    let old = read(
        &mut ctx,
        json!({"repo": PAYMENTS, "path": "src/price.rs", "as_of": "v1", "verbosity": "detailed"}),
    );
    assert_eq!(names(&old["outline"]), names(&whole["outline"]));
    for (then, now) in old["outline"].as_array().unwrap().iter().zip(outline) {
        assert_eq!(then["loc"]["lines"], now["loc"]["lines"]);
        assert_eq!(then["loc"]["commit"], f.c1.to_hex());
        assert_eq!(then["kind"], now["kind"]);
        assert_eq!(then.get("parent"), now.get("parent"));
        assert_eq!(then.get("signature"), now.get("signature"));
        assert!(then.get("refs").is_none(), "{then}");
        assert!(now.get("refs").is_some(), "{now}");
    }
    assert_eq!(cited_lines(&old), [price, round, span]);
    // An anchor at detailed, the same way.
    let anchored = read(
        &mut ctx,
        json!({"anchor": anchor("/src/price.rs#round", &f.c1), "verbosity": "detailed"}),
    );
    assert_eq!(names(&anchored["outline"]), ["round"]);
    assert_eq!(cited_lines(&anchored), [round]);

    // The outline's symbols and the citing lines were served, and are recorded.
    assert!(
        ctx.read_set
            .code
            .contains(&anchor("/src/price.rs#Quote.new", &f.c2))
    );
    assert!(
        ctx.read_set
            .code
            .contains(&anchor("/src/price.rs#Client.base", &f.c1))
    );
    assert_eq!(ctx.read_set.notes.len(), 1);
    assert_eq!(ctx.read_set.notes[0].path, "projects/pricing.md");
}

// ---------------------------------------------------------------------------
// The index is disposable, and heads move
// ---------------------------------------------------------------------------

/// Calls that cover every target and both levels, errors included.
fn calls(f: &Fixture) -> Vec<Value> {
    let (c1, c2) = (f.c1.to_hex(), f.c2.to_hex());
    vec![
        json!({"repo": PAYMENTS, "path": "src/price.rs"}),
        json!({"repo": PAYMENTS, "path": "src/price.rs", "verbosity": "detailed"}),
        json!({"repo": PAYMENTS, "path": "src/price.rs", "symbol": "Client.price", "verbosity": "detailed"}),
        json!({"repo": PAYMENTS, "path": "src/price.rs", "symbol": "new"}),
        json!({"repo": PAYMENTS, "path": "long.txt", "lines": [4, 20], "max_lines": 6}),
        json!({"repo": PAYMENTS, "path": "README.md", "ref": "release", "as_of": "2023-11-15", "verbosity": "detailed"}),
        json!({"repo": PAYMENTS, "path": "src/price.rs", "as_of": "v1", "verbosity": "detailed"}),
        json!({"repo": PAYMENTS, "path": "src/side.rs", "as_of": f.side.to_hex(), "verbosity": "detailed"}),
        json!({"repo": PAYMENTS, "path": "data/logo.bin"}),
        json!({"anchor": anchor("/src/price.rs#Client.price", &f.c1), "verbosity": "detailed"}),
        json!({"anchor": anchor("/src/price.rs#L3-L5", &f.c1)}),
        json!({"anchor": anchor("", &f.c2), "verbosity": "detailed"}),
        json!({"repo": PAYMENTS, "commit": c2, "max_lines": 9}),
        json!({"repo": PAYMENTS, "commit": c1, "path": "src", "verbosity": "detailed"}),
        json!({"repo": PAYMENTS, "commit": "side", "verbosity": "detailed"}),
        json!({"note": "Pricing"}),
        json!({"note": "projects/pricing.md", "verbosity": "detailed"}),
        json!({"note": "Pricing", "lines": [9, 12], "max_lines": 2, "verbosity": "detailed"}),
        json!({"note": "Pricing review", "verbosity": "detailed"}),
        json!({"note": "Dup"}),
    ]
}

/// Each call with its answer as the exact bytes a client would get.
fn answers(ctx: &mut Ctx, calls: &[Value]) -> Vec<(String, String)> {
    calls
        .iter()
        .map(|args| {
            let answer = match call_tool(ctx, "read", args) {
                Ok(answer) => answer,
                Err(e) => {
                    assert!(e.is_contract_code(), "read {args}: {e}");
                    assert_ne!(e.code(), "invalid_argument", "read {args}: {e}");
                    e.to_json()
                }
            };
            (args.to_string(), serde_json::to_string(&answer).unwrap())
        })
        .collect()
}

#[test]
fn answers_are_byte_identical_after_the_index_is_deleted_and_rebuilt() {
    let f = synced();
    let calls = calls(&f);
    let mut ctx = session(&f.t);
    let before = answers(&mut ctx, &calls);
    // The calls do what they are there for: most succeed, and five are errors (two
    // ambiguous names, a binary file, and two reads of an untracked commit, GC-6).
    let errors: Vec<&str> = before
        .iter()
        .filter(|(_, answer)| answer.starts_with("{\"error\""))
        .map(|(args, _)| args.as_str())
        .collect();
    assert_eq!(errors.len(), 5, "{errors:?}");
    // No integer id and no state value is in any answer, errors included.
    for (args, answer) in &before {
        let args: Value = serde_json::from_str(args).unwrap();
        assert_no_ids(&serde_json::from_str(answer).unwrap(), &args);
    }
    let read_set = ctx.read_set.clone();

    std::fs::remove_dir_all(f.t.root.index_dir()).unwrap();
    assert!(!f.t.root.index_dir().exists());
    // With the index gone, code is not indexed; the session does not need a restart.
    assert_eq!(
        code_of(&mut ctx, json!({"repo": PAYMENTS, "path": "src/price.rs"})),
        "not_indexed"
    );
    sync(&f.t);

    let after = answers(&mut ctx, &calls);
    assert_eq!(before.len(), after.len());
    for (was, is) in before.iter().zip(&after) {
        assert_eq!(was, is);
    }
    // A session that never saw the old index gives the same bytes too, and records
    // the same read-set.
    let mut fresh = session(&f.t);
    assert_eq!(answers(&mut fresh, &calls), before);
    assert_eq!(fresh.read_set, read_set);
}

#[test]
fn a_read_follows_a_head_that_moves_and_says_which_commit_it_read() {
    let mut f = synced();
    let mut ctx = session(&f.t);
    let text = long_text();

    let first = read(
        &mut ctx,
        json!({"repo": PAYMENTS, "path": "long.txt", "max_lines": 10}),
    );
    assert_eq!(first["loc"]["commit"], f.c2.to_hex());
    assert_eq!(first["next"], json!([11, 30]));

    // A push lands between two pages.
    let changed = text.replace("line 15\n", "line fifteen\n");
    f.repo.set_time(BASE_TIME + 3 * DAY);
    f.repo.write("long.txt", &changed);
    f.repo.write("src/price.rs", PRICE_V1);
    let c3 = f.repo.commit("Rename a line, and take the one back");
    sync(&f.t);

    // The next page is read at the new head, and loc says so: the caller can see that
    // the two pages are not of one version. read has no cursor to expire.
    let second = read(
        &mut ctx,
        json!({"repo": PAYMENTS, "path": "long.txt", "lines": first["next"], "max_lines": 10}),
    );
    assert_eq!(second["loc"]["commit"], c3.to_hex());
    assert!(second["text"].as_str().unwrap().contains("line fifteen\n"));
    // Pinned with as_of, the old version stays readable to its end.
    let pinned = read(
        &mut ctx,
        json!({"repo": PAYMENTS, "path": "long.txt", "lines": first["next"],
               "as_of": first["loc"]["commit"]}),
    );
    assert_eq!(pinned["loc"]["commit"], f.c2.to_hex());
    assert_eq!(
        format!(
            "{}{}",
            first["text"].as_str().unwrap(),
            pinned["text"].as_str().unwrap()
        ),
        text
    );
    // So does an anchor, which is how a note pins what it read.
    let anchored = read(&mut ctx, json!({"anchor": anchor("/long.txt#L15", &f.c2)}));
    assert_eq!(anchored["text"], "line 15\n");

    // A ref argument and the note's drift follow the new head.
    let head = read(
        &mut ctx,
        json!({"repo": PAYMENTS, "path": "long.txt", "ref": "main"}),
    );
    assert_eq!(head["text"], changed);
    assert_eq!(
        head["resolved"],
        json!([resolved("main", "ref", MAIN, &c3, "2023-11-17T22:13:20Z")])
    );
    let note = read(&mut ctx, json!({"note": "Pricing"}));
    let flagged: Vec<u64> = note["drift"]
        .as_array()
        .unwrap()
        .iter()
        .map(|d| d["line"].as_u64().unwrap())
        .collect();
    assert!(
        !flagged.contains(&u64::from(LINE_PRICE)),
        "the symbol is back to its pinned text: {flagged:?}"
    );
    // The old head is now an unindexed-head commit like any other: symbols are parsed.
    let old = read(
        &mut ctx,
        json!({"repo": PAYMENTS, "path": "src/price.rs", "symbol": "round",
               "as_of": f.c2.to_hex(), "verbosity": "detailed"}),
    );
    assert_eq!(old["loc"]["commit"], f.c2.to_hex());
    assert_eq!(names(&old["outline"]), ["round"]);

    match &serde_json::from_value::<ReadResult>(second).unwrap().loc {
        Loc::Code(loc) => assert_eq!(loc.commit, c3),
        other => panic!("{other:?}"),
    }
}

/// What the indexer leaves out of the text index is still in git: a file larger than
/// `max_text_bytes` is read, with its symbols parsed on the spot, and a symbolic link
/// is read as git stores it.
#[test]
fn a_file_the_indexer_skips_is_still_read_from_git() {
    let tmp = tempfile::tempdir().unwrap();
    let mut repo = TestRepo::init(tmp.path().join("upstream"));
    repo.write("src/price.rs", PRICE_V1);
    repo.write("small.rs", "fn tiny() {}\n");
    repo.symlink("link", "src/price.rs");
    let head = repo.commit("Add a file over the limit, a small one and a link");
    let config = format!(
        "schema = 2\norganisation = \"alex\"\n\n[people.alex]\n\n[index]\nmax_text_bytes = 64\n\n[[repo]]\nurl = {:?}\nid = {PAYMENTS:?}\n",
        repo.url()
    );
    assert!(PRICE_V1.len() > 64);
    let t = TestRoot::with_config(tmp.path().join("root"), &config);
    let lease = wait_for_lease(&t.root);
    let report = sync_all(&t.root, &lease, &SyncOptions::default()).unwrap();
    assert!(report.ok(), "{report:#?}");
    drop(lease);
    let mut ctx = session(&t);

    // The shard holds no text and no symbols for the large file.
    let view = ctx.views.repo(&ctx.root, PAYMENTS).unwrap();
    let indexed: (i64, i64) = view
        .conn
        .query_row(
            "SELECT (SELECT count(*) FROM blob WHERE text = 1), (SELECT count(*) FROM sym)",
            [],
            |r| Ok((r.get(0)?, r.get(1)?)),
        )
        .unwrap();
    assert_eq!(
        indexed,
        (2, 1),
        "small.rs and the link's target are text; the one symbol is small.rs's"
    );

    let whole = read(&mut ctx, json!({"repo": PAYMENTS, "path": "src/price.rs"}));
    assert_eq!(whole["text"], PRICE_V1);
    assert_eq!(whole["loc"]["commit"], head.to_hex());
    let round = read(
        &mut ctx,
        json!({"repo": PAYMENTS, "path": "src/price.rs", "symbol": "round", "verbosity": "detailed"}),
    );
    assert_eq!(round["loc"]["lines"], json!([27, 29]));
    assert_eq!(names(&round["outline"]), ["round"]);
    assert!(
        round["outline"][0].get("refs").is_none(),
        "the index has no count for it"
    );
    assert_eq!(round["cited_by"], json!([]));
    // The small file's symbols are the index's own, with their count.
    let tiny = read(
        &mut ctx,
        json!({"repo": PAYMENTS, "path": "small.rs", "symbol": "tiny", "verbosity": "detailed"}),
    );
    assert_eq!(tiny["text"], "fn tiny() {}\n");
    assert_eq!(tiny["outline"][0]["refs"], 0);

    let link = read(&mut ctx, json!({"repo": PAYMENTS, "path": "link"}));
    assert_eq!(
        link["text"], "src/price.rs",
        "the link's target, as git stores it"
    );
}
