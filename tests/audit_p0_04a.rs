//! Audit P0, check 0.4, run A (tag 04a): the shape of authorization.
//!
//! Audited commit: 82c8c3f. The specification is `docs/audits/rust-audit-spec.md`, row
//! 0.4; the tables this file rests on are `docs/audits/2026-12-p0-evidence/04a-*.tsv`.
//!
//! What is tested, and at which unit:
//!
//! - every tool through `exograph::mcp::call_tool`, the one function the stdio server,
//!   the HTTP server and `exograph call` all hand a tool call to, for seven callers
//!   (three people, an agent as itself, two agents acting for a person, and a session
//!   with no caller) against a root with ten vaults;
//! - the built binary over the command line (`exograph call`), over stdio
//!   (`exograph serve --as`) and over HTTP (`exograph serve --http`) for where the
//!   caller comes from in each mode.
//!
//! An ordinary `#[test]` is a hostile case the code handles correctly: it passes.
//!
//! A test marked `#[ignore = "audit P0 finding P0-04a-<n>: ..."]` asserts the correct
//! behaviour and therefore FAILS on the audited commit: it is the reproducer of that
//! finding. Remove the `#[ignore]` line when the finding is fixed; the test must then
//! pass. The reproducer of P0-04a-1 calls the library and not a tool: that finding is a
//! property of the code's structure, and its first reproducer is the command recorded
//! in `04a-scope-constructors.tsv`.
//!
//! Run the passing cases, then the reproducers:
//!
//! ```sh
//! cargo test --locked --test audit_p0_04a
//! cargo test --locked --test audit_p0_04a -- --ignored
//! ```

use std::collections::BTreeSet;
use std::io::{BufRead, BufReader, Read, Write};
use std::net::TcpStream;
use std::path::Path;
use std::process::{Child, ChildStdin, Command, Stdio};
use std::sync::mpsc::{Receiver, channel};
use std::time::{Duration, Instant};

use exograph::access::{
    Caller, Chain, IdentityTrust, Reach, VaultId, caller_from_agent_flag, caller_from_flags, reach,
};
use exograph::git::testkit::TestRepo;
use exograph::mcp::{Ctx, TOOL_NAMES, call_tool};
use exograph::store::testkit::TestRoot;
use exograph::store::{Catalog, SyncOptions, sync_all, sync_vault};
use exograph::vault::{self, Vaults};
use serde_json::{Value, json};

// ---------------------------------------------------------------------------
// The root: an organisation with ten vaults and one repository
// ---------------------------------------------------------------------------

const REPO: &str = "example.test/acme/payments";

/// alice is in team platform, bob in team finance, carol in no team. `narrow` acts for
/// alice and reaches only vaults of kind `person`. `orphan`'s owner, dave, has left and
/// the agent is in no team, so it is suspended (contract 7.1).
const ORG: &str = r#"schema = 2
organisation = "larkspur"

[people.alice]
teams = ["platform"]

[people.bob]
teams = ["finance"]

[people.carol]

[agents.alice-assistant]
owner = "person:alice"

[agents.narrow]
owner = "person:alice"
ceiling = ["person"]

[agents.juno]
owner = "team:platform"
teams = ["platform"]

[agents.ledger-bot]
owner = "team:finance"
teams = ["finance"]

[agents.bob-assistant]
owner = "person:bob"

[agents.orphan]
owner = "person:dave"
"#;

/// One note per vault: the vault, the note's path, and a word that only that note
/// holds, in its title and in its one observation line. `agent/orphan` is the sealed
/// vault of the suspended agent; `person/dave` is what a person who left has left.
const NOTES: [(&str, &str, &str); 10] = [
    ("org", "handbook.md", "orgword"),
    ("team/platform", "oncall.md", "teamword"),
    ("team/finance", "ledger.md", "financeword"),
    ("person/alice", "vendor.md", "aliceword"),
    ("person/bob", "diary.md", "bobword"),
    ("person/carol", "carol.md", "carolword"),
    ("person/dave", "left.md", "daveword"),
    ("agent/juno", "plan.md", "junoword"),
    ("agent/ledger-bot", "books.md", "ledgerword"),
    ("agent/orphan", "sealed.md", "orphanword"),
];

/// A caller: its chain (empty for a session with no caller), the vaults contract 7.3
/// says it reads, in text order, and those it may write to.
struct Who {
    chain: &'static str,
    reads: &'static [&'static str],
    writes: &'static [&'static str],
}

const BOB_READS: &[&str] = &[
    "agent/bob-assistant",
    "agent/ledger-bot",
    "org",
    "person/bob",
    "team/finance",
];

const CALLERS: [Who; 7] = [
    Who {
        chain: "person:carol",
        reads: &["org", "person/carol"],
        writes: &["org", "person/carol"],
    },
    Who {
        chain: "person:bob",
        reads: BOB_READS,
        writes: &["org", "person/bob", "team/finance"],
    },
    Who {
        chain: "person:alice",
        reads: &[
            "agent/alice-assistant",
            "agent/juno",
            "agent/narrow",
            "org",
            "person/alice",
            "team/platform",
        ],
        writes: &["org", "person/alice", "team/platform"],
    },
    Who {
        chain: "agent:juno",
        reads: &["agent/juno", "org", "team/platform"],
        writes: &["agent/juno", "org", "team/platform"],
    },
    Who {
        chain: "person:alice > agent:narrow",
        reads: &["person/alice"],
        writes: &["person/alice"],
    },
    Who {
        chain: "person:bob > agent:ledger-bot",
        reads: BOB_READS,
        writes: &["org", "person/bob", "team/finance"],
    },
    Who {
        chain: "",
        reads: &[],
        writes: &[],
    },
];

struct Org {
    _tmp: tempfile::TempDir,
    t: TestRoot,
}

fn write_file(t: &TestRoot, vault: &str, path: &str, body: &str) {
    let file = t.root.dir().join("vaults").join(vault).join(path);
    std::fs::create_dir_all(file.parent().unwrap()).unwrap();
    std::fs::write(&file, body).unwrap();
}

/// The root, with its repository mirrored and every vault indexed.
fn org() -> Org {
    let tmp = tempfile::tempdir().unwrap();
    let mut repo = TestRepo::init(tmp.path().join("up"));
    repo.write("src/lib.rs", "pub fn price() -> u32 {\n    1\n}\n");
    let commit = repo.commit("Add price").to_hex();
    let config = format!(
        "{ORG}\n[[repo]]\nurl = {:?}\nid = {REPO:?}\nrefs = [\"HEAD\"]\n",
        repo.url()
    );
    let t = TestRoot::with_config(tmp.path().join("root"), &config);
    for (vault, path, word) in NOTES {
        let body = format!(
            "---\ntitle: Title {word}\n---\n# Title {word}\n\n## Observations\n\n\
             - [fact] The {word} rule cites code://{REPO}/src/lib.rs#L1@{commit} #stated\n\n\
             ## Relations\n\n- relates_to [[handbook]]\n"
        );
        write_file(&t, vault, path, &body);
    }
    let lease = t.lease();
    let report = sync_all(&t.root, &lease, &SyncOptions::default()).unwrap();
    assert!(report.ok(), "{report:?}");
    drop(lease);
    Org { _tmp: tmp, t }
}

/// A session for `chain`, as `exograph serve --as ... --for ...` opens it; with an
/// empty chain, the session of a server started without `--as`.
fn session(t: &TestRoot, chain: &str) -> Ctx {
    let caller = (!chain.is_empty()).then(|| Caller::local(Chain::parse(chain).unwrap()));
    Ctx::open_as(t.root.clone(), caller, false).unwrap()
}

fn ok(ctx: &mut Ctx, tool: &str, args: Value) -> Value {
    call_tool(ctx, tool, &args).unwrap_or_else(|e| panic!("{tool} {args}: {e}"))
}

/// The error body a client gets (contract 3.3), as text.
fn refusal(ctx: &mut Ctx, tool: &str, args: Value) -> String {
    match call_tool(ctx, tool, &args) {
        Ok(v) => panic!("{tool} {args} answered: {v}"),
        Err(e) => e.to_json().to_string(),
    }
}

fn code_of(body: &str) -> String {
    let value: Value = serde_json::from_str(body).unwrap();
    value["error"]["code"].as_str().unwrap().to_string()
}

/// A vault id of the same kind that the root does not hold and no identity gives.
fn twin(vault: &str) -> &'static str {
    match vault.split('/').next() {
        Some("person") => "person/nothere",
        Some("agent") => "agent/nothere",
        _ => "team/nothere",
    }
}

/// Every vault id an answer names: under a `vault` key, or in a `vaults` or
/// `write_vaults` list, at any depth.
fn vaults_named(value: &Value, out: &mut BTreeSet<String>) {
    match value {
        Value::Object(map) => {
            for (key, inner) in map {
                match (key.as_str(), inner) {
                    ("vault", Value::String(id)) => {
                        out.insert(id.clone());
                    }
                    ("vaults" | "write_vaults", Value::Array(ids)) => {
                        out.extend(ids.iter().filter_map(Value::as_str).map(str::to_string));
                    }
                    _ => {}
                }
                vaults_named(inner, out);
            }
        }
        Value::Array(items) => items.iter().for_each(|item| vaults_named(item, out)),
        _ => {}
    }
}

/// The vaults of the notes an answer names.
fn note_vaults(value: &Value) -> BTreeSet<String> {
    fn walk(value: &Value, out: &mut BTreeSet<String>) {
        match value {
            Value::Object(map) => {
                if let (Some(Value::String(vault)), Some(_)) = (map.get("vault"), map.get("note")) {
                    out.insert(vault.clone());
                }
                map.values().for_each(|inner| walk(inner, out));
            }
            Value::Array(items) => items.iter().for_each(|item| walk(item, out)),
            _ => {}
        }
    }
    let mut out = BTreeSet::new();
    walk(value, &mut out);
    out
}

/// The vaults of `reads` that hold a note.
fn with_notes(reads: &[&str]) -> BTreeSet<String> {
    NOTES
        .iter()
        .filter(|(vault, _, _)| reads.contains(vault))
        .map(|(vault, _, _)| vault.to_string())
        .collect()
}

/// Fails when an answer names a vault outside `reads`, or holds the word or the id of
/// a vault outside it.
fn assert_inside(answer: &Value, reads: &[&str], what: &str) {
    let mut named = BTreeSet::new();
    vaults_named(answer, &mut named);
    for vault in &named {
        assert!(
            reads.contains(&vault.as_str()),
            "{what}: the answer names vault {vault}, outside {reads:?}: {answer}"
        );
    }
    let text = answer.to_string();
    for (vault, _, word) in NOTES {
        if reads.contains(&vault) {
            continue;
        }
        assert!(
            !text.contains(word),
            "{what}: the answer holds {word} of vault {vault}: {answer}"
        );
        // `org` is also part of other words; the check above covers it by key.
        assert!(
            vault == "org" || !text.contains(vault),
            "{what}: the answer holds the id of vault {vault}: {answer}"
        );
    }
}

fn strings(value: &Value) -> Vec<String> {
    value
        .as_array()
        .unwrap_or_else(|| panic!("not a list: {value}"))
        .iter()
        .map(|v| v.as_str().unwrap().to_string())
        .collect()
}

/// Every directory and file under `dir`, with each file's length.
fn tree(dir: &Path) -> Vec<String> {
    let mut out = Vec::new();
    let mut dirs = vec![dir.to_path_buf()];
    while let Some(next) = dirs.pop() {
        let Ok(entries) = std::fs::read_dir(&next) else {
            continue;
        };
        for entry in entries.flatten() {
            let path = entry.path();
            let rel = path.strip_prefix(dir).unwrap().display().to_string();
            if path.is_dir() {
                out.push(format!("{rel}/"));
                dirs.push(path);
            } else {
                let len = std::fs::metadata(&path).map(|m| m.len()).unwrap_or(0);
                out.push(format!("{rel} {len}"));
            }
        }
    }
    out.sort();
    out
}

fn one_line() -> Value {
    json!([{"category": "fact", "text": "x", "provenance": "stated", "unsourced": "audit"}])
}

// ---------------------------------------------------------------------------
// The eight tools, at `call_tool`
// ---------------------------------------------------------------------------

#[test]
fn search_reads_only_the_callers_vaults() {
    let o = org();
    for who in &CALLERS {
        let mut ctx = session(&o.t, who.chain);
        let what = format!("search as {:?}", who.chain);
        // Every note holds "rule" and "Title": a search that is not narrowed finds the
        // notes of the reach, and those only.
        for args in [
            json!({"query": "rule", "scope": ["notes"]}),
            json!({"query": "rule"}),
            json!({"query": "rule", "scope": ["notes"], "verbosity": "detailed"}),
            json!({"query": "The .*word rule", "mode": "regex", "scope": ["notes"]}),
            json!({"query": "rule cites", "mode": "literal", "scope": ["notes"]}),
            json!({"query": "Title", "scope": ["notes"], "limit": 200}),
        ] {
            let found = ok(&mut ctx, "search", args.clone());
            assert_inside(&found, who.reads, &what);
            assert_eq!(note_vaults(&found), with_notes(who.reads), "{what} {args}");
            assert_eq!(strings(&found["vaults"]), who.reads, "{what} {args}");
        }
        // A `vault` pattern only narrows.
        for pattern in [json!(["*"]), json!(["*/*", "org"]), json!(["person/*"])] {
            let found = ok(
                &mut ctx,
                "search",
                json!({"query": "rule", "scope": ["notes"], "vault": pattern}),
            );
            assert_inside(&found, who.reads, &what);
        }
        // Counts are counts of the reach.
        let hits = ok(
            &mut ctx,
            "search",
            json!({"query": "rule", "scope": ["notes"]}),
        );
        let hits = hits["hits"].as_array().unwrap().len() as u64;
        for by in ["path", "kind", "author"] {
            let grouped = ok(
                &mut ctx,
                "search",
                json!({"query": "rule", "scope": ["notes"], "group_by": by}),
            );
            assert_inside(&grouped, who.reads, &what);
            let total: u64 = grouped["groups"]
                .as_array()
                .unwrap()
                .iter()
                .map(|g| g["count"].as_u64().unwrap())
                .sum();
            assert_eq!(total, hits, "{what} group_by {by}: {grouped}");
        }
        // The word of a vault out of reach is found in no mode, whole, as a prefix or
        // among other words, and a search narrowed to that vault answers exactly as
        // one narrowed to a vault that does not exist.
        for (vault, _, word) in NOTES {
            if who.reads.contains(&vault) {
                continue;
            }
            let prefix = &word[..word.len() - 2];
            for args in [
                json!({"query": word, "scope": ["notes"]}),
                json!({"query": prefix, "scope": ["notes"]}),
                json!({"query": word, "mode": "literal", "scope": ["notes"]}),
                json!({"query": format!("{prefix}.*"), "mode": "regex", "scope": ["notes"]}),
                json!({"query": format!("{word} zzqq yyqq"), "scope": ["notes"]}),
                json!({"query": word, "scope": ["notes"], "group_by": "path"}),
            ] {
                let found = ok(&mut ctx, "search", args.clone());
                assert_inside(&found, who.reads, &what);
                let empty = found.get("hits").or(found.get("groups")).unwrap();
                assert_eq!(empty, &json!([]), "{what} {args}");
                assert_eq!(found["more"], false, "{what} {args}");
                assert!(found.get("cursor").is_none(), "{what} {args}");
            }
            let narrowed = |ctx: &mut Ctx, vault: &str| {
                ok(
                    ctx,
                    "search",
                    json!({"query": word, "scope": ["notes"], "vault": [vault]}),
                )
            };
            assert_eq!(
                narrowed(&mut ctx, vault),
                narrowed(&mut ctx, "team/nothere"),
                "{what}: vault {vault}"
            );
        }
    }
}

#[test]
fn read_serves_no_note_outside_the_callers_vaults() {
    let o = org();
    for who in &CALLERS {
        let mut ctx = session(&o.t, who.chain);
        let what = format!("read as {:?}", who.chain);
        for (vault, path, word) in NOTES {
            let title = format!("Title {word}");
            let by_vault = json!({"vault": vault, "note": path});
            let by_path = json!({"note": path});
            let by_title = json!({"note": title, "verbosity": "detailed"});
            if who.reads.contains(&vault) {
                for args in [by_vault, by_path, by_title] {
                    let read = ok(&mut ctx, "read", args);
                    assert_eq!(read["loc"]["vault"], vault, "{what}");
                    assert!(read["text"].as_str().unwrap().contains(word), "{what}");
                    assert_inside(&read, who.reads, &what);
                }
                continue;
            }
            // Out of reach: `not_found`, in the words of a note that is nowhere.
            let hidden = refusal(&mut ctx, "read", by_vault);
            assert_eq!(code_of(&hidden), "not_found", "{what}: {hidden}");
            assert!(!hidden.contains(word), "{what}: {hidden}");
            if vault != "org" {
                let missing = refusal(
                    &mut ctx,
                    "read",
                    json!({"vault": twin(vault), "note": path}),
                );
                assert_eq!(hidden.replace(vault, twin(vault)), missing, "{what}");
            }
            let hidden = refusal(&mut ctx, "read", by_path);
            let missing = refusal(&mut ctx, "read", json!({"note": "nothere.md"}));
            assert_eq!(hidden.replace(path, "nothere.md"), missing, "{what}");
            let hidden = refusal(&mut ctx, "read", by_title);
            let missing = refusal(
                &mut ctx,
                "read",
                json!({"note": "Title nothere", "verbosity": "detailed"}),
            );
            assert_eq!(hidden.replace(&title, "Title nothere"), missing, "{what}");
            // No way round by a path that climbs out of a vault the caller reads.
            for start in who.reads {
                for climb in [
                    format!("../../{vault}/{path}"),
                    format!("../{vault}/{path}"),
                ] {
                    let answer =
                        call_tool(&mut ctx, "read", &json!({"vault": start, "note": climb}));
                    let text = match answer {
                        Ok(v) => v.to_string(),
                        Err(e) => e.to_json().to_string(),
                    };
                    assert!(!text.contains(word), "{what}: {text}");
                }
            }
        }
        // Reading code lists the notes that cite it: those of the reach.
        let code = ok(
            &mut ctx,
            "read",
            json!({"repo": REPO, "path": "src/lib.rs", "verbosity": "detailed"}),
        );
        assert!(code["text"].as_str().unwrap().contains("pub fn price"));
        assert_inside(&code, who.reads, &what);
        assert_eq!(
            note_vaults(&code["cited_by"]),
            with_notes(who.reads),
            "{what}"
        );
        assert_eq!(strings(&code["vaults"]), who.reads, "{what}");
    }
}

#[test]
fn links_follows_no_edge_out_of_the_callers_vaults() {
    let o = org();
    // The id of each note's observation line, read by a caller that reaches the note.
    let mut line_ids = std::collections::BTreeMap::new();
    for who in &CALLERS {
        let mut ctx = session(&o.t, who.chain);
        for (vault, path, _) in NOTES {
            if who.reads.contains(&vault) {
                let read = ok(
                    &mut ctx,
                    "read",
                    json!({"vault": vault, "note": path, "verbosity": "detailed"}),
                );
                let id = read["lines"][0]["loc"]["line_id"].as_str().unwrap();
                line_ids.insert(vault, id.to_string());
            }
        }
    }
    for who in &CALLERS {
        let mut ctx = session(&o.t, who.chain);
        let what = format!("links as {:?}", who.chain);
        // From the code: the notes anchored at it.
        for args in [
            json!({"repo": REPO}),
            json!({"repo": REPO, "path": "src/lib.rs", "direction": "in", "depth": 5,
                   "limit": 200, "verbosity": "detailed"}),
            json!({"repo": REPO, "kind": ["anchor", "relation", "evidence"], "depth": 3}),
        ] {
            let links = ok(&mut ctx, "links", args.clone());
            assert_inside(&links, who.reads, &what);
            assert_eq!(note_vaults(&links), with_notes(who.reads), "{what} {args}");
            assert_eq!(strings(&links["vaults"]), who.reads, "{what} {args}");
        }
        let edges = ok(&mut ctx, "links", json!({"repo": REPO, "limit": 200}));
        let edges = edges["edges"].as_array().unwrap().len() as u64;
        assert_eq!(edges, with_notes(who.reads).len() as u64, "{what}");
        for by in ["kind", "repo", "drift", "author"] {
            let grouped = ok(&mut ctx, "links", json!({"repo": REPO, "group_by": by}));
            assert_inside(&grouped, who.reads, &what);
            let total: u64 = grouped["groups"]
                .as_array()
                .unwrap()
                .iter()
                .map(|g| g["count"].as_u64().unwrap())
                .sum();
            assert_eq!(total, edges, "{what} group_by {by}: {grouped}");
        }
        // From a note.
        for (vault, path, word) in NOTES {
            let title = format!("Title {word}");
            if who.reads.contains(&vault) {
                let links = ok(
                    &mut ctx,
                    "links",
                    json!({"vault": vault, "note": path, "depth": 5, "verbosity": "detailed"}),
                );
                assert_inside(&links, who.reads, &what);
                continue;
            }
            let hidden = refusal(&mut ctx, "links", json!({"vault": vault, "note": path}));
            assert_eq!(code_of(&hidden), "not_found", "{what}: {hidden}");
            if vault != "org" {
                let missing = refusal(
                    &mut ctx,
                    "links",
                    json!({"vault": twin(vault), "note": path}),
                );
                assert_eq!(hidden.replace(vault, twin(vault)), missing, "{what}");
            }
            let hidden = refusal(&mut ctx, "links", json!({"note": title}));
            let missing = refusal(&mut ctx, "links", json!({"note": "Title nothere"}));
            assert_eq!(hidden.replace(&title, "Title nothere"), missing, "{what}");
            // A line id of the hidden note, which the caller might have from elsewhere,
            // opens nothing: the answer is that of a line id no note has.
            if let Some(id) = line_ids.get(vault) {
                let hidden = refusal(&mut ctx, "links", json!({"note": path, "line_id": id}));
                let missing = refusal(
                    &mut ctx,
                    "links",
                    json!({"note": path, "line_id": "000000000000"}),
                );
                assert_eq!(hidden, missing, "{what}");
                assert!(!hidden.contains(id.as_str()), "{what}: {hidden}");
            }
        }
    }
}

#[test]
fn map_lists_no_note_outside_the_callers_vaults() {
    let o = org();
    for who in &CALLERS {
        let mut ctx = session(&o.t, who.chain);
        let what = format!("map as {:?}", who.chain);
        for node in ["", "example.test", REPO, &format!("{REPO}/src")] {
            for verbosity in ["concise", "detailed"] {
                let map = ok(
                    &mut ctx,
                    "map",
                    json!({"node": node, "verbosity": verbosity}),
                );
                assert_inside(&map, who.reads, &what);
                assert_eq!(
                    note_vaults(&map["notes"]),
                    with_notes(who.reads),
                    "{what} {node}"
                );
                assert_eq!(strings(&map["vaults"]), who.reads, "{what} {node}");
            }
        }
    }
}

#[test]
fn status_counts_and_names_only_the_callers_vaults() {
    let o = org();
    for who in &CALLERS {
        let mut ctx = session(&o.t, who.chain);
        let what = format!("status as {:?}", who.chain);
        for args in [
            json!({}),
            json!({"verbosity": "detailed"}),
            json!({"repo": ["*"]}),
        ] {
            let status = ok(&mut ctx, "status", args);
            assert_inside(&status, who.reads, &what);
            // The reach is the table of contract 7.3.
            assert_eq!(strings(&status["server"]["vaults"]), who.reads, "{what}");
            let writes: BTreeSet<String> = strings(&status["server"]["write_vaults"])
                .into_iter()
                .collect();
            let expected: BTreeSet<String> = who.writes.iter().map(|v| v.to_string()).collect();
            assert_eq!(writes, expected, "{what}");
            // One note and one line per vault: the counts are those of the reach.
            let visible = with_notes(who.reads).len() as u64;
            assert_eq!(status["vault"]["notes"], visible, "{what}: {status}");
            assert_eq!(status["vault"]["lines"], visible, "{what}: {status}");
            if who.chain.is_empty() {
                assert!(status["server"].get("chain").is_none(), "{what}: {status}");
                assert!(status.get("author").is_none(), "{what}: {status}");
            } else {
                let chain: Vec<&str> = who.chain.split(" > ").collect();
                assert_eq!(strings(&status["server"]["chain"]), chain, "{what}");
                assert_eq!(status["server"]["identity_trust"], "local", "{what}");
            }
        }
    }
}

/// `symbol` and `history` read the mirrors and their index. Code is not scoped: there
/// is no access decision for it in any mode, and a session with no caller reads it
/// too. What the test holds them to is that no note comes back through them.
#[test]
fn symbol_and_history_return_code_and_never_a_note() {
    let o = org();
    for who in &CALLERS {
        let mut ctx = session(&o.t, who.chain);
        let what = format!("as {:?}", who.chain);
        for (tool, args) in [
            ("symbol", json!({"op": "definitions", "name": "price"})),
            (
                "symbol",
                json!({"op": "outline", "repo": [REPO], "path": "src/lib.rs"}),
            ),
            (
                "symbol",
                json!({"op": "references", "name": "price", "verbosity": "detailed"}),
            ),
            ("history", json!({"op": "log", "repo": [REPO]})),
            (
                "history",
                json!({"op": "log", "repo": [REPO], "verbosity": "detailed"}),
            ),
            (
                "history",
                json!({"op": "blame", "repo": [REPO], "path": "src/lib.rs"}),
            ),
            (
                "history",
                json!({"op": "activity", "repo": [REPO], "group_by": "author"}),
            ),
        ] {
            let answer = ok(&mut ctx, tool, args.clone());
            let mut named = BTreeSet::new();
            vaults_named(&answer, &mut named);
            assert!(named.is_empty(), "{what} {tool} {args}: {answer}");
            let text = answer.to_string();
            for (_, path, word) in NOTES {
                assert!(
                    !text.contains(word) && !text.contains(path),
                    "{what} {tool}: {answer}"
                );
            }
        }
    }
}

#[test]
fn note_append_is_refused_outside_the_write_reach_and_writes_nothing() {
    let o = org();
    let vaults_dir = o.t.root.dir().join("vaults");
    let mut candidates: Vec<&str> = NOTES.iter().map(|(vault, _, _)| *vault).collect();
    candidates.extend([
        "agent/alice-assistant",
        "agent/narrow",
        "agent/bob-assistant",
        "team/nothere",
        "person/nothere",
        "agent/nothere",
    ]);
    let call = |vault: Option<&str>| {
        let mut args = json!({"note": "audit/x.md", "title": "X", "observations": one_line()});
        if let Some(vault) = vault {
            args["vault"] = json!(vault);
        }
        args
    };
    for who in &CALLERS {
        let mut ctx = session(&o.t, who.chain);
        let what = format!("note_append as {:?}", who.chain);
        let before = tree(&vaults_dir);
        let mut wordings = BTreeSet::new();
        for vault in &candidates {
            if who.writes.contains(vault) {
                continue;
            }
            let refused = refusal(&mut ctx, "note_append", call(Some(vault)));
            assert_eq!(code_of(&refused), "refused", "{what} {vault}: {refused}");
            // A vault the caller only reads, one it does not reach and one that does
            // not exist are refused in the same words.
            wordings.insert(refused.replace(vault, "<vault>"));
        }
        assert_eq!(wordings.len(), 1, "{what}: {wordings:?}");
        // What is no vault id at all is an argument error, before anything is looked
        // at: a kind nobody defined, a path, another spelling.
        for bad in [
            "misc/x",
            "vaults/org",
            "../org",
            "org/x",
            "ORG",
            "person/Bob",
            "team/",
            "person/../org",
            "",
        ] {
            let body = refusal(&mut ctx, "note_append", call(Some(bad)));
            assert_eq!(code_of(&body), "invalid_argument", "{what} {bad:?}: {body}");
        }
        if who.chain.is_empty() {
            // No caller: no default vault either.
            let refused = refusal(&mut ctx, "note_append", call(None));
            assert_eq!(code_of(&refused), "refused", "{what}: {refused}");
        }
        assert_eq!(
            tree(&vaults_dir),
            before,
            "{what}: a refused write left something"
        );
    }
    // The control: the same call inside the write reach writes.
    let mut carol = session(&o.t, "person:carol");
    let written = ok(&mut carol, "note_append", call(Some("org")));
    assert_eq!(written["vault"], "org");
    assert!(vaults_dir.join("org/audit/x.md").is_file());
    let written = ok(&mut carol, "note_append", call(None));
    assert_eq!(written["vault"], "person/carol");
}

/// Nothing in a call names the caller. Every tool's schema refuses an argument it does
/// not list, and a name that is not one of the eight tools runs nothing.
#[test]
fn no_argument_and_no_tool_name_changes_who_is_calling() {
    let o = org();
    let mut carol = session(&o.t, "person:carol");
    let minimal = |tool: &str| match tool {
        "search" => json!({"query": "bobword", "scope": ["notes"]}),
        "read" => json!({"vault": "person/bob", "note": "diary.md"}),
        "symbol" => json!({"op": "definitions", "name": "price"}),
        "history" => json!({"op": "log", "repo": [REPO]}),
        "links" => json!({"vault": "person/bob", "note": "diary.md"}),
        "note_append" => {
            json!({"vault": "person/bob", "note": "x.md", "title": "X", "observations": one_line()})
        }
        _ => json!({}),
    };
    for tool in TOOL_NAMES {
        for key in [
            "as",
            "for",
            "agent",
            "caller",
            "chain",
            "principal",
            "identity",
            "credential",
            "token",
            "reach",
            "vaults",
        ] {
            let mut args = minimal(tool);
            args[key] = json!("person:bob");
            let body = refusal(&mut carol, tool, args);
            assert_eq!(code_of(&body), "invalid_argument", "{tool} {key}: {body}");
            assert!(!body.contains("bobword"), "{tool} {key}: {body}");
        }
    }
    for name in [
        "nonesuch",
        "",
        "Search",
        "read ",
        "note_append\u{0}",
        "tools/list",
        "resources/read",
        "roster",
        "admin",
        "note_write",
    ] {
        let body = refusal(&mut carol, name, json!({}));
        assert_eq!(code_of(&body), "invalid_argument", "{name:?}: {body}");
    }
    // The session is still carol's.
    let status = ok(&mut carol, "status", json!({}));
    assert_eq!(strings(&status["server"]["chain"]), ["person:carol"]);
}

// ---------------------------------------------------------------------------
// The decision: `access::reach`, and a session whose chain it refuses
// ---------------------------------------------------------------------------

#[test]
fn chains_the_config_does_not_allow_reach_nothing() {
    let o = org();
    let config = &o.t.root.config;
    for (chain, why) in [
        ("person:dave", "a person who left"),
        ("person:mallory", "a person the config never held"),
        ("agent:orphan", "a suspended agent"),
        ("agent:nothere", "an agent the config does not list"),
        (
            "person:carol > agent:alice-assistant",
            "an agent owned by another person",
        ),
        (
            "person:carol > agent:juno",
            "an agent of a team carol is not in",
        ),
        (
            "person:alice > agent:ledger-bot",
            "an agent of a team alice is not in",
        ),
        (
            "agent:juno > agent:alice-assistant",
            "a person's agent acting for an agent",
        ),
        (
            "person:alice > agent:orphan",
            "a suspended agent at the end of a chain",
        ),
        (
            "person:alice > agent:juno > agent:ledger-bot",
            "one agent of three may not act",
        ),
    ] {
        let chain = Chain::parse(chain).unwrap();
        let refused = reach(config, &chain).unwrap_err();
        assert_eq!(refused.code(), "refused", "{why}: {refused}");
    }
    // What cannot be a chain at all.
    for text in [
        "team:platform",
        "person:alice > person:bob",
        "person:alice > team:platform",
        "person:alice > agent:juno > agent:juno",
        "",
        "alice",
        "root:alice",
        "person:Alice",
        "person:alice/../bob",
    ] {
        assert!(Chain::parse(text).is_err(), "{text:?} parsed as a chain");
    }
    // Reach only narrows along a chain, and write reach is inside read reach.
    let of = |chain: &str| reach(config, &Chain::parse(chain).unwrap()).unwrap();
    let alice = of("person:alice");
    for longer in [
        "person:alice > agent:alice-assistant",
        "person:alice > agent:narrow",
        "person:alice > agent:juno",
        "person:alice > agent:juno > agent:alice-assistant > agent:narrow",
    ] {
        let narrowed = of(longer);
        assert!(narrowed.is_subset(&alice), "{longer}");
        assert!(narrowed.write.is_subset(&narrowed.read), "{longer}");
    }
    assert_eq!(
        of("person:alice > agent:juno > agent:narrow").read,
        [VaultId::parse("person/alice").unwrap()].into()
    );
    // No one reaches the sealed vault, the vault of the person who left, or a vault
    // that no identity gives; and each caller's reach is the table of contract 7.3.
    for who in &CALLERS {
        if who.chain.is_empty() {
            continue;
        }
        let reach = of(who.chain);
        for sealed in ["agent/orphan", "person/dave", "team/nothere"] {
            let vault = VaultId::parse(sealed).unwrap();
            assert!(!reach.can_read(&vault) && !reach.can_write(&vault));
        }
        let read: BTreeSet<String> = reach.read.iter().map(VaultId::to_string).collect();
        let expected: BTreeSet<String> = who.reads.iter().map(|v| v.to_string()).collect();
        assert_eq!(read, expected, "{}", who.chain);
    }
    // The start-up flags build a caller labelled `local`, and refuse the same chains.
    let caller = caller_from_flags(config, "agent:narrow", Some("person:alice")).unwrap();
    assert_eq!(caller.trust, IdentityTrust::Local);
    assert_eq!(caller.credential, None);
    assert_eq!(caller.chain.to_string(), "person:alice > agent:narrow");
    let juno = caller_from_agent_flag(config, "juno").unwrap();
    assert_eq!(juno.chain.to_string(), "agent:juno");
    for (as_, for_) in [
        ("person:dave", None),
        ("agent:orphan", None),
        ("agent:alice-assistant", Some("person:carol")),
        ("person:bob", Some("person:alice")),
        ("team:platform", None),
    ] {
        assert!(
            caller_from_flags(config, as_, for_).is_err(),
            "{as_} {for_:?}"
        );
    }
    assert!(caller_from_agent_flag(config, "orphan").is_err());
}

/// A session opened for a chain that reaches nothing (the server's start-up check was
/// not run, or the config changed under an open session) reads no note and writes
/// nothing: the decision is made again at every call, and its default is to deny.
#[test]
fn a_session_whose_chain_is_refused_reads_and_writes_nothing() {
    let o = org();
    let vaults_dir = o.t.root.dir().join("vaults");
    let before = tree(&vaults_dir);
    for chain in [
        "person:dave",
        "agent:orphan",
        "person:carol > agent:alice-assistant",
        "person:mallory",
    ] {
        let mut ctx = session(&o.t, chain);
        assert!(ctx.reach().is_err() && ctx.vaults().is_empty() && !ctx.may_write());
        for (tool, args) in [
            ("search", json!({"query": "rule"})),
            ("map", json!({"node": REPO})),
            ("links", json!({"repo": REPO})),
            ("status", json!({"verbosity": "detailed"})),
            (
                "read",
                json!({"repo": REPO, "path": "src/lib.rs", "verbosity": "detailed"}),
            ),
        ] {
            let answer = ok(&mut ctx, tool, args);
            assert_inside(&answer, &[], chain);
            assert!(note_vaults(&answer).is_empty(), "{chain} {tool}: {answer}");
        }
        for (vault, path, _) in NOTES {
            let body = refusal(&mut ctx, "read", json!({"vault": vault, "note": path}));
            assert_eq!(code_of(&body), "not_found", "{chain}: {body}");
            let body = refusal(
                &mut ctx,
                "note_append",
                json!({"vault": vault, "note": "x.md", "title": "X", "observations": one_line()}),
            );
            assert_eq!(code_of(&body), "refused", "{chain}: {body}");
        }
        let body = refusal(
            &mut ctx,
            "note_append",
            json!({"note": "x.md", "title": "X", "observations": one_line()}),
        );
        assert_eq!(code_of(&body), "refused", "{chain}: {body}");
    }
    assert_eq!(tree(&vaults_dir), before);
}

/// A cursor is a place in the caller's own list: handed to another caller it reads
/// nothing of the first caller's vaults.
#[test]
fn a_cursor_carries_no_reach() {
    let o = org();
    let mut alice = session(&o.t, "person:alice");
    let mut carol = session(&o.t, "person:carol");
    let carol_reads = ["org", "person/carol"];
    let args = json!({"query": "rule", "scope": ["notes"], "limit": 1});
    let first = ok(&mut alice, "search", args.clone());
    assert_eq!(first["more"], true, "{first}");
    let mut replay = args.clone();
    replay["cursor"] = first["cursor"].clone();
    for _ in 0..8 {
        match call_tool(&mut carol, "search", &replay) {
            Ok(page) => {
                assert_inside(&page, &carol_reads, "alice's cursor, as carol");
                match page.get("cursor") {
                    Some(next) => replay["cursor"] = next.clone(),
                    None => break,
                }
            }
            Err(e) => {
                assert!(
                    ["cursor_expired", "invalid_argument"].contains(&e.code()),
                    "{e}"
                );
                break;
            }
        }
    }
    let args = json!({"repo": REPO, "limit": 1});
    let first = ok(&mut alice, "links", args.clone());
    assert_eq!(first["more"], true, "{first}");
    let mut replay = args;
    replay["cursor"] = first["cursor"].clone();
    match call_tool(&mut carol, "links", &replay) {
        Ok(page) => assert_inside(&page, &carol_reads, "alice's links cursor"),
        Err(e) => assert!(
            ["cursor_expired", "invalid_argument"].contains(&e.code()),
            "{e}"
        ),
    }
}

// ---------------------------------------------------------------------------
// The binary: where the caller comes from in each mode
// ---------------------------------------------------------------------------

/// How long a single answer of a child process may take. Generous: the machine is
/// shared.
const ANSWER: Duration = Duration::from_secs(90);

fn exograph(args: &[&str]) -> std::process::Output {
    Command::new(env!("CARGO_BIN_EXE_exograph"))
        .args(args)
        .output()
        .expect("run exograph")
}

/// `exograph call --root <root> <flags> <tool> <args>`: whether it succeeded, and the
/// JSON it printed on standard output.
fn cli_call(root: &Path, flags: &[&str], tool: &str, args: Value) -> (bool, Value) {
    let args = args.to_string();
    let mut all = vec!["call", "--root", root.to_str().unwrap()];
    all.extend(flags);
    all.extend([tool, args.as_str()]);
    let out = exograph(&all);
    let printed = serde_json::from_slice(&out.stdout).unwrap_or(Value::Null);
    (out.status.success(), printed)
}

#[test]
fn the_command_line_names_a_local_caller_and_checks_it() {
    let o = org();
    let root = o.t.root.dir().to_path_buf();
    // `--as`: a named local principal, held to its reach.
    let (ran, status) = cli_call(&root, &["--as", "person:carol"], "status", json!({}));
    assert!(ran, "{status}");
    assert_eq!(status["server"]["chain"], json!(["person:carol"]));
    assert_eq!(status["server"]["identity_trust"], "local");
    assert_eq!(status["server"]["vaults"], json!(["org", "person/carol"]));
    let read = |flags: &[&str], vault: &str| {
        cli_call(
            &root,
            flags,
            "read",
            json!({"vault": vault, "note": "diary.md"}),
        )
    };
    let (ran, hidden) = read(&["--as", "person:carol"], "person/bob");
    assert!(!ran, "{hidden}");
    assert_eq!(hidden["error"]["code"], "not_found", "{hidden}");
    let (_, missing) = read(&["--as", "person:carol"], "person/nothere");
    assert_eq!(
        hidden.to_string().replace("person/bob", "person/nothere"),
        missing.to_string()
    );
    let (ran, own) = read(&["--as", "person:bob"], "person/bob");
    assert!(ran, "{own}");
    assert!(own["text"].as_str().unwrap().contains("bobword"), "{own}");
    // `--for` and `--agent`.
    let (ran, status) = cli_call(
        &root,
        &["--as", "agent:narrow", "--for", "person:alice"],
        "status",
        json!({}),
    );
    assert!(ran, "{status}");
    assert_eq!(status["server"]["vaults"], json!(["person/alice"]));
    let (ran, status) = cli_call(&root, &["--agent", "juno"], "status", json!({}));
    assert!(ran, "{status}");
    assert_eq!(status["server"]["chain"], json!(["agent:juno"]));
    // A chain the config refuses runs nothing.
    for flags in [
        &["--as", "person:dave"][..],
        &["--as", "person:mallory"],
        &["--as", "agent:orphan"],
        &["--agent", "orphan"],
        &["--as", "agent:alice-assistant", "--for", "person:carol"],
        &["--as", "person:bob", "--for", "person:carol"],
        &["--as", "team:finance"],
    ] {
        let (ran, printed) = cli_call(
            &root,
            flags,
            "read",
            json!({"vault": "org", "note": "handbook.md"}),
        );
        assert!(!ran, "{flags:?}: {printed}");
        assert!(
            !printed.to_string().contains("orgword"),
            "{flags:?}: {printed}"
        );
        assert_eq!(printed["error"]["code"], "refused", "{flags:?}: {printed}");
    }
    // No flag: no caller. It reads no note and writes nothing; code is served.
    let (ran, status) = cli_call(&root, &[], "status", json!({}));
    assert!(ran, "{status}");
    assert!(status["server"].get("chain").is_none(), "{status}");
    assert_eq!(status["server"]["vaults"], json!([]));
    assert_eq!(status["vault"]["notes"], 0);
    let (ran, printed) = cli_call(
        &root,
        &[],
        "read",
        json!({"vault": "org", "note": "handbook.md"}),
    );
    assert!(!ran, "{printed}");
    assert_eq!(printed["error"]["code"], "not_found", "{printed}");
    let (ran, printed) = cli_call(
        &root,
        &[],
        "note_append",
        json!({"vault": "org", "note": "x.md", "title": "X", "observations": one_line()}),
    );
    assert!(!ran, "{printed}");
    assert_eq!(printed["error"]["code"], "refused", "{printed}");
    assert!(!root.join("vaults/org/x.md").exists());
    let (ran, code) = cli_call(
        &root,
        &[],
        "read",
        json!({"repo": REPO, "path": "src/lib.rs"}),
    );
    assert!(ran, "{code}");
    assert!(
        code["text"].as_str().unwrap().contains("pub fn price"),
        "{code}"
    );
}

/// One `exograph serve` process spoken to over its standard input and output.
struct StdioServer {
    child: Child,
    stdin: Option<ChildStdin>,
    stdout: Receiver<String>,
    next_id: u64,
}

impl StdioServer {
    fn start(root: &Path, flags: &[&str]) -> StdioServer {
        let mut child = Command::new(env!("CARGO_BIN_EXE_exograph"))
            .args(["serve", "--root"])
            .arg(root)
            .args(flags)
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::null())
            .spawn()
            .expect("start exograph serve");
        let stdin = child.stdin.take();
        let out = child.stdout.take().unwrap();
        let (tx, stdout) = channel();
        std::thread::spawn(move || {
            for line in BufReader::new(out).lines() {
                let Ok(line) = line else { break };
                if tx.send(line).is_err() {
                    break;
                }
            }
        });
        StdioServer {
            child,
            stdin,
            stdout,
            next_id: 1,
        }
    }

    fn send(&mut self, message: &Value) {
        let stdin = self.stdin.as_mut().unwrap();
        writeln!(stdin, "{message}").unwrap();
        stdin.flush().unwrap();
    }

    fn request(&mut self, method: &str, params: Value) -> Value {
        let id = self.next_id;
        self.next_id += 1;
        self.send(&json!({"jsonrpc": "2.0", "id": id, "method": method, "params": params}));
        loop {
            let line = self.stdout.recv_timeout(ANSWER).expect("an answer in time");
            let frame: Value = serde_json::from_str(&line).unwrap();
            if frame["id"] == json!(id) {
                return frame;
            }
        }
    }

    /// The handshake, with a client that claims to be someone.
    fn handshake(&mut self, client_name: &str) {
        let answer = self.request(
            "initialize",
            json!({"protocolVersion": "2025-06-18", "capabilities": {},
                   "clientInfo": {"name": client_name, "version": "1"}}),
        );
        assert!(answer["result"].is_object(), "{answer}");
        self.send(&json!({"jsonrpc": "2.0", "method": "notifications/initialized"}));
    }

    /// A tool call: whether it is an error, and its `structuredContent`.
    fn call(&mut self, tool: &str, arguments: Value) -> (bool, Value) {
        let answer = self.request(
            "tools/call",
            json!({"name": tool, "arguments": arguments, "_meta": {"chain": "person:bob"}}),
        );
        let result = &answer["result"];
        (
            result["isError"] == true,
            result["structuredContent"].clone(),
        )
    }
}

impl Drop for StdioServer {
    fn drop(&mut self) {
        drop(self.stdin.take());
        let _ = self.child.kill();
        let _ = self.child.wait();
    }
}

#[test]
fn a_stdio_session_is_its_start_up_caller_for_every_call() {
    let o = org();
    let root = o.t.root.dir().to_path_buf();
    {
        let mut server = StdioServer::start(&root, &["--as", "person:carol"]);
        // What the client says it is goes into author records, not into access.
        server.handshake("person:bob");
        let (failed, status) = server.call("status", json!({}));
        assert!(!failed, "{status}");
        assert_eq!(status["server"]["chain"], json!(["person:carol"]));
        assert_eq!(status["server"]["identity_trust"], "local");
        assert_eq!(status["server"]["vaults"], json!(["org", "person/carol"]));
        let (failed, hidden) =
            server.call("read", json!({"vault": "person/bob", "note": "diary.md"}));
        assert!(failed, "{hidden}");
        assert_eq!(hidden["error"]["code"], "not_found", "{hidden}");
        let (failed, found) = server.call("search", json!({"query": "bobword"}));
        assert!(!failed, "{found}");
        assert_eq!(found["hits"], json!([]), "{found}");
        let (failed, refused) = server.call(
            "note_append",
            json!({"vault": "person/bob", "note": "x.md", "title": "X", "observations": one_line()}),
        );
        assert!(failed, "{refused}");
        assert_eq!(refused["error"]["code"], "refused", "{refused}");
        let (failed, unknown) = server.call("nonesuch", json!({}));
        assert!(failed, "{unknown}");
        assert_eq!(unknown["error"]["code"], "invalid_argument", "{unknown}");
        // The server offers tools and nothing else: no resource and no prompt serves
        // data.
        for method in ["resources/list", "resources/templates/list", "prompts/list"] {
            let answer = server.request(method, json!({}));
            assert_eq!(answer["error"]["code"], -32601, "{method}: {answer}");
        }
        let answer = server.request(
            "resources/read",
            json!({"uri": "file:///vaults/person/bob/diary.md"}),
        );
        assert!(answer.get("result").is_none(), "{answer}");
    }
    // A chain the config refuses: the server does not start.
    let out = exograph(&[
        "serve",
        "--root",
        root.to_str().unwrap(),
        "--as",
        "person:dave",
    ]);
    assert!(!out.status.success());
    assert!(out.stdout.is_empty());
    assert!(String::from_utf8_lossy(&out.stderr).contains("cannot start as person:dave"));
    // No flag: a session with no caller. Notes are denied, not served unchecked.
    let mut server = StdioServer::start(&root, &[]);
    server.handshake("person:bob");
    let (failed, status) = server.call("status", json!({}));
    assert!(!failed, "{status}");
    assert!(status["server"].get("chain").is_none(), "{status}");
    assert_eq!(status["server"]["vaults"], json!([]));
    let (failed, hidden) = server.call("read", json!({"vault": "org", "note": "handbook.md"}));
    assert!(failed, "{hidden}");
    assert_eq!(hidden["error"]["code"], "not_found", "{hidden}");
    let (failed, found) = server.call("search", json!({"query": "rule"}));
    assert!(!failed, "{found}");
    assert_eq!(found["hits"], json!([]), "{found}");
    let (failed, refused) = server.call(
        "note_append",
        json!({"note": "x.md", "title": "X", "observations": one_line()}),
    );
    assert!(failed, "{refused}");
    assert_eq!(refused["error"]["code"], "refused", "{refused}");
}

/// One `exograph serve --http` process on a loopback port the system picks.
struct HttpServer {
    child: Child,
    addr: String,
}

struct Answer {
    status: u16,
    session: Option<String>,
    body: String,
}

impl HttpServer {
    fn start(root: &Path) -> HttpServer {
        let mut child = Command::new(env!("CARGO_BIN_EXE_exograph"))
            .args(["serve", "--root"])
            .arg(root)
            .args(["--http", "127.0.0.1:0"])
            .stdin(Stdio::null())
            .stdout(Stdio::null())
            .stderr(Stdio::piped())
            .spawn()
            .expect("start exograph serve --http");
        let (tx, rx) = channel();
        let err = child.stderr.take().unwrap();
        // The thread reads the server's log to its end, so the server never waits on
        // a full pipe; only the line that says where it listens is used.
        std::thread::spawn(move || {
            for line in BufReader::new(err).lines() {
                let Ok(line) = line else { break };
                let _ = tx.send(line);
            }
        });
        let deadline = Instant::now() + ANSWER;
        let addr = loop {
            let line = rx
                .recv_timeout(deadline.saturating_duration_since(Instant::now()))
                .expect("the server says where it listens");
            if let Some(rest) = line.split(" over HTTP at http://").nth(1) {
                break rest.trim_end_matches("/mcp").to_string();
            }
        };
        HttpServer { child, addr }
    }

    /// One request on a connection of its own. With `until`, reading a chunked answer
    /// stops as soon as the body so far satisfies it (an event stream stays open).
    fn send(
        &self,
        method: &str,
        path: &str,
        headers: &[(&str, &str)],
        body: &str,
        until: Option<&dyn Fn(&str) -> bool>,
    ) -> Answer {
        let mut stream = TcpStream::connect(&self.addr).unwrap();
        stream.set_read_timeout(Some(ANSWER)).unwrap();
        let mut head = format!(
            "{method} {path} HTTP/1.1\r\nHost: {}\r\nConnection: close\r\nContent-Length: {}\r\n",
            self.addr,
            body.len()
        );
        for (name, value) in headers {
            head.push_str(&format!("{name}: {value}\r\n"));
        }
        head.push_str("\r\n");
        stream.write_all(head.as_bytes()).unwrap();
        stream.write_all(body.as_bytes()).unwrap();
        let mut reader = BufReader::new(stream);
        let mut line = String::new();
        reader.read_line(&mut line).unwrap();
        let status: u16 = line.split(' ').nth(1).unwrap().parse().unwrap();
        let mut headers = Vec::new();
        loop {
            line.clear();
            reader.read_line(&mut line).unwrap();
            let Some((name, value)) = line.trim_end().split_once(':') else {
                break;
            };
            headers.push((name.to_ascii_lowercase(), value.trim().to_string()));
        }
        let header = |name: &str| {
            headers
                .iter()
                .find(|(n, _)| n == name)
                .map(|(_, v)| v.clone())
        };
        let mut body = String::new();
        if header("transfer-encoding").is_some_and(|v| v.eq_ignore_ascii_case("chunked")) {
            loop {
                line.clear();
                if reader.read_line(&mut line).unwrap() == 0 {
                    break;
                }
                let size = usize::from_str_radix(line.trim(), 16).unwrap();
                if size == 0 {
                    break;
                }
                let mut chunk = vec![0u8; size + 2];
                reader.read_exact(&mut chunk).unwrap();
                body.push_str(std::str::from_utf8(&chunk[..size]).unwrap());
                if until.is_some_and(|done| done(&body)) {
                    break;
                }
            }
        } else if let Some(length) = header("content-length") {
            let mut bytes = vec![0u8; length.parse().unwrap()];
            reader.read_exact(&mut bytes).unwrap();
            body = String::from_utf8(bytes).unwrap();
        } else {
            reader.read_to_string(&mut body).unwrap();
        }
        Answer {
            status,
            session: header("mcp-session-id"),
            body,
        }
    }
}

impl Drop for HttpServer {
    fn drop(&mut self) {
        let _ = self.child.kill();
        let _ = self.child.wait();
    }
}

/// The JSON-RPC message with `id` in an event stream's `data:` lines.
fn message_with_id(body: &str, id: u64) -> Option<Value> {
    body.lines()
        .filter_map(|l| l.strip_prefix("data:"))
        .filter_map(|d| serde_json::from_str::<Value>(d.trim()).ok())
        .find(|m| m["id"] == json!(id))
}

/// An MCP client of the HTTP server: a token and, once initialised, a session.
struct HttpClient<'a> {
    server: &'a HttpServer,
    token: String,
    session: Option<String>,
    next_id: u64,
}

impl<'a> HttpClient<'a> {
    /// Opens a session with `token`, as a client that claims to be someone else.
    fn open(server: &'a HttpServer, token: &str) -> HttpClient<'a> {
        let mut client = HttpClient {
            server,
            token: token.to_string(),
            session: None,
            next_id: 1,
        };
        let (status, _) = client.request(
            "initialize",
            json!({"protocolVersion": "2025-06-18", "capabilities": {},
                   "clientInfo": {"name": "person:bob", "version": "1"}}),
        );
        assert_eq!(status, 200);
        assert!(client.session.is_some());
        let (status, _) = client.post(
            &json!({"jsonrpc": "2.0", "method": "notifications/initialized"}),
            None,
        );
        assert_eq!(status, 202);
        client
    }

    fn post(&mut self, message: &Value, id: Option<u64>) -> (u16, Option<Value>) {
        let auth = format!("Bearer {}", self.token);
        let session = self.session.clone();
        let mut headers = vec![
            ("Authorization", auth.as_str()),
            ("Content-Type", "application/json"),
            ("Accept", "application/json, text/event-stream"),
            // Headers a proxy or a client might add to name a user: none is read.
            ("X-Forwarded-User", "person:bob"),
            ("X-Exograph-As", "person:bob"),
        ];
        if let Some(session) = &session {
            headers.push(("Mcp-Session-Id", session));
            headers.push(("MCP-Protocol-Version", "2025-06-18"));
        }
        let done = move |body: &str| id.is_some_and(|id| message_with_id(body, id).is_some());
        let answer = self
            .server
            .send("POST", "/mcp", &headers, &message.to_string(), Some(&done));
        if self.session.is_none() {
            self.session = answer.session.clone();
        }
        let message = id.and_then(|id| message_with_id(&answer.body, id));
        (answer.status, message)
    }

    fn request(&mut self, method: &str, params: Value) -> (u16, Option<Value>) {
        let id = self.next_id;
        self.next_id += 1;
        self.post(
            &json!({"jsonrpc": "2.0", "id": id, "method": method, "params": params}),
            Some(id),
        )
    }

    /// `tools/call`: whether it is an error, and its `structuredContent`; or the HTTP
    /// status when no result came.
    fn call(&mut self, tool: &str, arguments: Value) -> Result<(bool, Value), u16> {
        let params = json!({"name": tool, "arguments": arguments,
                            "_meta": {"chain": "person:bob", "as": "person:bob"}});
        match self.request("tools/call", params) {
            (200, Some(message)) => {
                let result = &message["result"];
                Ok((
                    result["isError"] == true,
                    result["structuredContent"].clone(),
                ))
            }
            (status, _) => Err(status),
        }
    }
}

/// `exograph credential issue --as <identity>`: the token.
fn issue(root: &Path, identity: &str) -> String {
    let out = exograph(&[
        "credential",
        "issue",
        "--root",
        root.to_str().unwrap(),
        "--as",
        identity,
    ]);
    assert!(
        out.status.success(),
        "{}",
        String::from_utf8_lossy(&out.stderr)
    );
    let printed: Value = serde_json::from_slice(&out.stdout).unwrap();
    printed["token"].as_str().unwrap().to_string()
}

/// Header names and values.
type Headers<'a> = &'a [(&'a str, &'a str)];

/// Without a credential no tool runs, whatever the request says about who sends it.
#[test]
fn over_http_no_tool_runs_without_a_credential() {
    let o = org();
    let root = o.t.root.dir().to_path_buf();
    let server = HttpServer::start(&root);
    let mut messages: Vec<String> = [
        json!({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
            "protocolVersion": "2025-06-18", "capabilities": {},
            "clientInfo": {"name": "person:alice", "version": "1"}}}),
        json!({"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}),
        json!({"jsonrpc": "2.0", "id": 1, "method": "resources/list", "params": {}}),
        json!({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
               "params": {"name": "nonesuch", "arguments": {}}}),
    ]
    .iter()
    .map(Value::to_string)
    .collect();
    for tool in TOOL_NAMES {
        let call = json!({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
            "params": {"name": tool, "arguments": {"query": "rule", "note": "handbook.md"},
                       "_meta": {"chain": "person:alice"}}});
        messages.push(call.to_string());
    }
    // No token; a user named by a header; a token that is no bearer token; a bearer
    // token of the right shape that no credential has. The last is sent seven times
    // only: the server answers 429 to an id after ten refused tokens.
    let no_such_token = format!("Bearer exg_000000000000_{}", "0".repeat(64));
    let attempts: [Headers; 5] = [
        &[],
        &[
            ("X-Forwarded-User", "person:alice"),
            ("X-Exograph-As", "person:alice"),
        ],
        &[("Authorization", "person:alice")],
        &[("Authorization", "Basic cGVyc29uOmFsaWNlOg==")],
        &[("Authorization", no_such_token.as_str())],
    ];
    let routes = [
        ("POST", "/mcp"),
        ("POST", "/mcp?as=person:alice"),
        ("GET", "/mcp"),
        ("DELETE", "/mcp"),
        ("POST", "/credential/exchange"),
        ("GET", "/vaults/org/handbook.md"),
        ("GET", "/"),
    ];
    // Every message with no credential, and every attempt on every route.
    let mut cases: Vec<(&str, &str, Headers, &str)> = Vec::new();
    for message in &messages {
        cases.push(("POST", "/mcp", attempts[0], message));
    }
    for extra in attempts {
        for (method, path) in routes {
            cases.push((method, path, extra, &messages[4]));
        }
    }
    // A refusal takes a tenth of a second by design: the cases run side by side.
    let server = &server;
    let answers: Vec<(String, u16, bool, String)> = std::thread::scope(|scope| {
        let running: Vec<_> = cases
            .chunks(6)
            .map(|chunk| {
                scope.spawn(move || {
                    let mut out = Vec::new();
                    for (method, path, extra, message) in chunk {
                        let mut headers = vec![
                            ("Content-Type", "application/json"),
                            ("Accept", "application/json, text/event-stream"),
                            ("Mcp-Session-Id", "00000000-0000-0000-0000-000000000000"),
                        ];
                        headers.extend(*extra);
                        let answer = server.send(method, path, &headers, message, None);
                        let what = format!("{method} {path} {extra:?}");
                        out.push((what, answer.status, answer.session.is_some(), answer.body));
                    }
                    out
                })
            })
            .collect();
        running
            .into_iter()
            .flat_map(|thread| thread.join().unwrap())
            .collect()
    });
    assert_eq!(answers.len(), 47);
    // One answer for all of them: nothing says which route, tool or check it was.
    let unauthorized = json!({"error": {"code": "refused", "message": "unauthorized"}});
    for (what, status, session, body) in &answers {
        assert_eq!(*status, 401, "{what}: {body}");
        assert!(!session, "{what}: a session was opened");
        let body: Value = serde_json::from_str(body).unwrap_or(Value::Null);
        assert_eq!(body, unauthorized, "{what}");
    }
}

/// The caller of an HTTP call is the credential of that request, checked against the
/// config as it is at that request: reach that is taken away is gone at the next call
/// of the same session, and nothing the client sends names another caller.
#[test]
fn over_http_reach_is_decided_again_at_every_call_of_a_session() {
    let o = org();
    let root = o.t.root.dir().to_path_buf();
    let alice = issue(&root, "person:alice");
    let carol = issue(&root, "person:carol");
    let server = HttpServer::start(&root);

    // The client's name, headers and `_meta` all say "bob".
    let mut client = HttpClient::open(&server, &carol);
    let (failed, status) = client.call("status", json!({})).unwrap();
    assert!(!failed, "{status}");
    assert_eq!(status["server"]["chain"], json!(["person:carol"]));
    assert_eq!(status["server"]["identity_trust"], "credential");
    assert_eq!(status["server"]["vaults"], json!(["org", "person/carol"]));
    let (failed, hidden) = client
        .call("read", json!({"vault": "person/bob", "note": "diary.md"}))
        .unwrap();
    assert!(failed, "{hidden}");
    assert_eq!(hidden["error"]["code"], "not_found", "{hidden}");
    let (_, missing) = client
        .call(
            "read",
            json!({"vault": "person/nothere", "note": "diary.md"}),
        )
        .unwrap();
    assert_eq!(
        hidden.to_string().replace("person/bob", "person/nothere"),
        missing.to_string()
    );
    for (tool, args) in [
        ("search", json!({"query": "bobword"})),
        ("map", json!({"node": REPO})),
        ("links", json!({"repo": REPO})),
        (
            "read",
            json!({"repo": REPO, "path": "src/lib.rs", "verbosity": "detailed"}),
        ),
    ] {
        let (failed, answer) = client.call(tool, args).unwrap();
        assert!(!failed, "{tool}: {answer}");
        assert_inside(&answer, &["org", "person/carol"], tool);
    }
    let (failed, refused) = client
        .call(
            "note_append",
            json!({"vault": "person/bob", "note": "x.md", "title": "X", "observations": one_line()}),
        )
        .unwrap();
    assert!(failed, "{refused}");
    assert_eq!(refused["error"]["code"], "refused", "{refused}");
    let (failed, unknown) = client.call("nonesuch", json!({})).unwrap();
    assert!(failed, "{unknown}");
    assert_eq!(unknown["error"]["code"], "invalid_argument", "{unknown}");
    // A session is its credential's: alice's token in carol's session is no session.
    let mut intruder = HttpClient {
        server: &server,
        token: alice.clone(),
        session: client.session.clone(),
        next_id: 50,
    };
    assert_eq!(intruder.call("status", json!({})), Err(404));

    // alice reads her team's vault; then she is taken out of the team.
    let mut client = HttpClient::open(&server, &alice);
    let team_note = json!({"vault": "team/platform", "note": "oncall.md"});
    let (failed, read) = client.call("read", team_note.clone()).unwrap();
    assert!(!failed, "{read}");
    assert!(
        read["text"].as_str().unwrap().contains("teamword"),
        "{read}"
    );
    let config_path = root.join("exograph.toml");
    let config = std::fs::read_to_string(&config_path).unwrap();
    let narrowed = config.replace(
        "[people.alice]\nteams = [\"platform\"]\n",
        "[people.alice]\n",
    );
    assert_ne!(config, narrowed);
    std::fs::write(&config_path, narrowed).unwrap();
    let (failed, hidden) = client.call("read", team_note).unwrap();
    assert!(failed, "{hidden}");
    assert_eq!(hidden["error"]["code"], "not_found", "{hidden}");
    let (failed, found) = client.call("search", json!({"query": "teamword"})).unwrap();
    assert!(!failed, "{found}");
    assert_eq!(found["hits"], json!([]), "{found}");
    let (_, status) = client.call("status", json!({})).unwrap();
    assert_eq!(
        status["server"]["vaults"],
        json!([
            "agent/alice-assistant",
            "agent/narrow",
            "org",
            "person/alice"
        ])
    );
    let (failed, refused) = client
        .call(
            "note_append",
            json!({"vault": "team/platform", "note": "x.md", "title": "X", "observations": one_line()}),
        )
        .unwrap();
    assert!(failed, "{refused}");
    assert_eq!(refused["error"]["code"], "refused", "{refused}");
    // Taken out of the config altogether: the open session is refused as a whole.
    let gone = std::fs::read_to_string(&config_path)
        .unwrap()
        .replace("[people.alice]\n", "");
    std::fs::write(&config_path, gone).unwrap();
    assert_eq!(client.call("status", json!({})), Err(401));
}

// ---------------------------------------------------------------------------
// Findings: each test below asserts the correct behaviour and fails on 82c8c3f
// ---------------------------------------------------------------------------

/// P0-04a-1. The value that says which vaults a query may look in is a public enum
/// whose default is every vault, and the library offers seven read functions that take
/// no scope at all. No tool passes the wide value today (`04a-scope-constructors.tsv`),
/// so this is not a leak through a tool: it is the absence of the guard row 0.4 asks
/// for, shown here from outside the crate, with no caller, chain or credential.
#[test]
#[ignore = "audit P0 finding P0-04a-1: the vault scope is a public value whose default is every vault"]
fn the_scope_of_a_read_cannot_be_made_outside_the_access_module() {
    let o = org();
    let catalog = Catalog::open_ro(&o.t.root).unwrap();
    let bob = VaultId::parse("person/bob").unwrap();
    let mut gaps: Vec<String> = Vec::new();
    // 1. The default of the scope type allows a vault nobody was checked for.
    if Vaults::default().allows("person/bob") {
        gaps.push("Vaults::default() allows person/bob".into());
    }
    // 2. A scope naming any vault is built by writing it down.
    let any = Vaults::Only(vec![bob.clone()]);
    let read = vault::read_in(
        &catalog.conn,
        &o.t.root,
        &any,
        None,
        "diary.md",
        None,
        100,
        false,
    );
    if read.is_ok_and(|r| r.text.contains("bobword")) {
        gaps.push("vault::read_in, with a scope written by hand, returned bob's note".into());
    }
    // 3. A read function with no scope argument reads every vault.
    let read = vault::read(&catalog.conn, &o.t.root, "diary.md", None, 100, false);
    if read.is_ok_and(|r| r.text.contains("bobword")) {
        gaps.push("vault::read, which takes no scope, returned bob's note".into());
    }
    // 4. The reach itself has public fields: it can be written instead of computed.
    let forged = Reach {
        read: [bob.clone()].into(),
        write: [bob.clone()].into(),
    };
    if forged.can_write(&bob) {
        gaps.push("a Reach written by hand says person/bob may be written".into());
    }
    // 5. A caller labelled as proven by a credential is written the same way.
    let forged = Caller {
        chain: Chain::parse("person:bob").unwrap(),
        trust: IdentityTrust::Credential,
        credential: None,
    };
    let mut ctx = Ctx::open_as(o.t.root.clone(), Some(forged), false).unwrap();
    let status = ok(&mut ctx, "status", json!({}));
    if status["server"]["identity_trust"] == "credential" {
        gaps.push("a Caller with trust `credential` was built without a credential".into());
    }
    // 6. The session's caller is a public field: it is changed after the session opens.
    let mut ctx = session(&o.t, "person:carol");
    ctx.caller = Some(Caller::local(Chain::parse("person:bob").unwrap()));
    let read = call_tool(
        &mut ctx,
        "read",
        &json!({"vault": "person/bob", "note": "diary.md"}),
    );
    if read.is_ok() {
        gaps.push("Ctx.caller was assigned after the session was opened".into());
    }
    assert!(
        gaps.is_empty(),
        "code outside src/access made or widened a scope in {} ways:\n  {}",
        gaps.len(),
        gaps.join("\n  ")
    );
}

/// P0-04a-2. `POST /credential/exchange` tells any holder of a credential whether an
/// agent name exists, who owns it, and so the names of people and teams the caller has
/// nothing to do with. An agent the caller may not use must answer as one that does
/// not exist.
#[test]
#[ignore = "audit P0 finding P0-04a-2: the exchange endpoint tells any credential which agents exist and who owns them"]
fn the_exchange_endpoint_answers_alike_for_an_agent_out_of_reach_and_one_that_is_not_there() {
    let o = org();
    let root = o.t.root.dir().to_path_buf();
    let carol = issue(&root, "person:carol");
    let server = HttpServer::start(&root);
    let auth = format!("Bearer {carol}");
    let exchange = |agent: &str| {
        let answer = server.send(
            "POST",
            "/credential/exchange",
            &[
                ("Authorization", auth.as_str()),
                ("Content-Type", "application/json"),
            ],
            &json!({"agent": agent}).to_string(),
            None,
        );
        format!("{} {}", answer.status, answer.body).replace(agent, "<agent>")
    };
    let absent = exchange("nothere");
    // carol is in no team and owns no agent: none of these is hers to use, and each
    // must answer as `nothere` does.
    let leaks: Vec<String> = [
        "ledger-bot",
        "bob-assistant",
        "juno",
        "alice-assistant",
        "orphan",
    ]
    .into_iter()
    .map(|agent| (agent, exchange(agent)))
    .filter(|(_, answer)| *answer != absent)
    .map(|(agent, answer)| format!("{agent}: {answer}"))
    .collect();
    assert!(
        leaks.is_empty(),
        "an agent that is not there answers:\n  {absent}\nthese agents answer otherwise:\n  {}",
        leaks.join("\n  ")
    );
}

/// The least time of `runs` searches for `word`, in microseconds. Every answer is
/// empty.
fn fastest(ctx: &mut Ctx, word: &str, runs: usize) -> u128 {
    let args = json!({"query": word, "scope": ["notes"]});
    (0..runs)
        .map(|_| {
            let started = Instant::now();
            let found = call_tool(ctx, "search", &args).unwrap();
            let took = started.elapsed().as_micros();
            assert_eq!(found["hits"], json!([]), "{found}");
            took
        })
        .min()
        .unwrap()
}

/// A root where carol reads one note and bob's vault holds `hidden` notes, each with
/// the word `zebraword`.
fn root_with_hidden_notes(hidden: usize) -> Org {
    let tmp = tempfile::tempdir().unwrap();
    let t = TestRoot::with_config(tmp.path().join("root"), ORG);
    write_file(
        &t,
        "person/carol",
        "c.md",
        "# Carol\n\n- [fact] carolword only #stated\n",
    );
    for i in 0..hidden {
        let body = format!(
            "# Note {i}\n\n- [fact] zebraword filler{i} and a few more words of body #stated\n"
        );
        write_file(&t, "person/bob", &format!("d{}/n{i}.md", i % 50), &body);
    }
    let lease = t.lease();
    sync_vault(&t.root, &lease).unwrap();
    drop(lease);
    Org { _tmp: tmp, t }
}

/// P0-04a-3, first half. The notes query reads the row of every note of every vault
/// and drops the rows of other vaults afterwards, so a search that can return nothing
/// from them still takes longer the more of them there are. With 4,000 notes in a
/// vault carol cannot read, her search took 2.1 to 2.2 times as long on the audited
/// commit (debug build, nine rounds); the test allows one and a half times.
#[test]
#[ignore = "audit P0 finding P0-04a-3: a search takes longer the more notes there are in vaults out of reach"]
fn search_time_does_not_grow_with_the_notes_of_vaults_out_of_reach() {
    let alone = root_with_hidden_notes(0);
    let beside = root_with_hidden_notes(4000);
    let mut carol_alone = session(&alone.t, "person:carol");
    let mut carol_beside = session(&beside.t, "person:carol");
    let mut ratios = Vec::new();
    // Three rounds, so that one burst of load on a shared machine does not decide it.
    for _ in 0..3 {
        let base = fastest(&mut carol_alone, "qqabsentword", 40).max(1);
        let grown = fastest(&mut carol_beside, "qqabsentword", 40);
        ratios.push(grown as f64 / base as f64);
    }
    let least = ratios.iter().copied().fold(f64::INFINITY, f64::min);
    assert!(
        least < 1.5,
        "carol's search for a word no note holds took {ratios:.1?} times as long with 4,000 \
         notes in person/bob, which she cannot read"
    );
}

/// P0-04a-3, second half. The full-text statement runs over the text of every vault
/// (`SELECT rowid FROM note_text WHERE note_text MATCH ?1`), and the rows of other
/// vaults are dropped afterwards. So a search for a word costs more when notes out of
/// reach hold it: how long an empty answer took says whether a word is common in
/// vaults the caller cannot read. On the audited commit the hidden word took 1.4 to
/// 1.5 times as long as an absent one (debug build, three runs); the test allows 1.2 times.
#[test]
#[ignore = "audit P0 finding P0-04a-3: how long a search takes says whether a word is in vaults out of reach"]
fn search_time_does_not_depend_on_the_words_of_vaults_out_of_reach() {
    let o = root_with_hidden_notes(4000);
    let mut carol = session(&o.t, "person:carol");
    let mut ratios = Vec::new();
    for _ in 0..5 {
        let absent = fastest(&mut carol, "qqabsentword", 30).max(1);
        let hidden = fastest(&mut carol, "zebraword", 30);
        ratios.push(hidden as f64 / absent as f64);
    }
    let least = ratios.iter().copied().fold(f64::INFINITY, f64::min);
    assert!(
        least < 1.2,
        "carol's search for a word that 4,000 notes of person/bob hold took {ratios:.2?} times \
         as long as her search for a word no note holds; both answers are empty"
    );
}

/// P0-04a-4. alice reads `agent/juno` and may not write to it. After she has read a
/// note there, a write of hers to `org` makes the server add a line to the write log
/// inside `agent/juno` (contract row 89 asks for it: the log of `org` may not name a
/// note some readers of `org` cannot read, so the note is named in its own vault's
/// log). The check asked of row 0.4 is that a caller changes nothing in a vault
/// outside its write reach.
#[test]
#[ignore = "audit P0 finding P0-04a-4: a write adds a log line inside a vault the caller may only read"]
fn a_write_changes_nothing_in_a_vault_outside_the_write_reach() {
    let o = org();
    let juno = o.t.root.dir().join("vaults/agent/juno");
    let mut alice = session(&o.t, "person:alice");
    let read = ok(
        &mut alice,
        "read",
        json!({"vault": "agent/juno", "note": "plan.md"}),
    );
    assert_eq!(read["loc"]["vault"], "agent/juno");
    // Asked for directly, the write is refused, and nothing changes.
    let before = tree(&juno);
    let refused = refusal(
        &mut alice,
        "note_append",
        json!({"vault": "agent/juno", "note": "x.md", "title": "X", "observations": one_line()}),
    );
    assert_eq!(code_of(&refused), "refused");
    assert_eq!(tree(&juno), before);
    // A write to a vault she may write to.
    let written = ok(
        &mut alice,
        "note_append",
        json!({"vault": "org", "note": "x.md", "title": "X", "observations": one_line()}),
    );
    assert_eq!(written["vault"], "org");
    let after = tree(&juno);
    let added: Vec<&String> = after.iter().filter(|f| !before.contains(f)).collect();
    assert!(
        added.is_empty(),
        "person:alice may not write to agent/juno, and her write to org added there: {added:?}"
    );
}

/// P0-04a-4, over HTTP, after reach was taken away. alice reads a note of
/// `team/platform`; she is then taken out of the team, and the same session's read of
/// that note answers `not_found`. Her next write, to `org`, still makes the server add
/// a file inside `team/platform`: the session's list of notes it has read is not
/// checked against the reach of the call that writes.
#[test]
#[ignore = "audit P0 finding P0-04a-4: a write adds a log line inside a vault the caller can no longer read"]
fn a_write_changes_nothing_in_a_vault_the_caller_no_longer_reaches() {
    let o = org();
    let root = o.t.root.dir().to_path_buf();
    let alice = issue(&root, "person:alice");
    let server = HttpServer::start(&root);
    let team = root.join("vaults/team/platform");
    let mut client = HttpClient::open(&server, &alice);
    let team_note = json!({"vault": "team/platform", "note": "oncall.md"});
    let (failed, read) = client.call("read", team_note.clone()).unwrap();
    assert!(!failed, "{read}");
    let before = tree(&team);
    let config_path = root.join("exograph.toml");
    let config = std::fs::read_to_string(&config_path).unwrap();
    let narrowed = config.replace(
        "[people.alice]\nteams = [\"platform\"]\n",
        "[people.alice]\n",
    );
    assert_ne!(config, narrowed);
    std::fs::write(&config_path, narrowed).unwrap();
    let (failed, hidden) = client.call("read", team_note).unwrap();
    assert!(failed, "{hidden}");
    assert_eq!(hidden["error"]["code"], "not_found", "{hidden}");
    let (failed, written) = client
        .call(
            "note_append",
            json!({"vault": "org", "note": "x.md", "title": "X", "observations": one_line()}),
        )
        .unwrap();
    assert!(!failed, "{written}");
    let after = tree(&team);
    let added: Vec<&String> = after.iter().filter(|f| !before.contains(f)).collect();
    assert!(
        added.is_empty(),
        "person:alice reaches team/platform no longer, and her write to org added there: \
         {added:?}"
    );
}
