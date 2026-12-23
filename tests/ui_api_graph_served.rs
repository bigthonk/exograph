//! `GET /api/graph` as a server answers it, past what `tests/ui_api_graph.rs` asks over
//! HTTP. Every request goes to the binary `ui_binary` names, so with
//! `EXOGRAPH_UI_TEST_BIN` set these tests are about the portable rewrite; the expected
//! answers are the original's, computed in process over the same root.
//!
//! - Every page of every readable vault, followed by the server's own cursors, on days
//!   before, on and after each end of a line's validity.
//! - No edge has an end the caller cannot open: it starts at a note of its page, and
//!   ends at a note the vault lists or a repository in `reefs`, also when a note points
//!   at a missing note, at one in another vault, or at one deleted since. A source the
//!   caller can read may be missing from a list of sources cut to fit, which says so.
//! - Vaults with no notes, and a root with none at all.
//! - A page that is too large holds fewer notes and loses none; a note too large for a
//!   page is cut and says so.
//! - A cursor expires when a readable vault or a tracked repository changes, and not
//!   when a vault the caller cannot read does.

mod ui_binary;
mod ui_routes;

use std::collections::BTreeSet;
use std::process::Command;

use exograph::access::{Caller, Chain};
use exograph::mcp::Ctx;
use exograph::mcp::api::READ_ANSWER_LIMIT;
use exograph::mcp::api::graph::{GraphQuery, answer};
use exograph::store::testkit::TestRoot;
use exograph::store::{SyncOptions, sync_all};
use serde_json::{Value, json};
use ui_routes::{Answer, CALLERS, ELSEWHERE, Org, REPO, Server, Who, encode, issue, org};

fn path_of(q: &GraphQuery) -> String {
    let mut out = Vec::new();
    for (key, value) in [
        ("vault", &q.vault),
        ("folder", &q.folder),
        ("as_of", &q.as_of),
        ("cursor", &q.cursor),
    ] {
        if let Some(value) = value {
            out.push(format!("{key}={}", encode(value)));
        }
    }
    format!("/api/graph?{}", out.join("&"))
}

fn ask(server: &Server, token: &str, q: &GraphQuery) -> Answer {
    server.get(&path_of(q), token)
}

/// Every page the server gives for `q`, each checked against the original's.
fn pages(o: &Org, server: &Server, token: &str, who: &Who, q: &GraphQuery) -> Vec<Value> {
    let mut ctx = who.ctx(o);
    let mut q = q.clone();
    let mut out = Vec::new();
    loop {
        let what = format!("{} {}", who.chain, path_of(&q));
        let got = ask(server, token, &q);
        assert_eq!(got.status, 200, "{what}: {}", got.body);
        assert!(got.body.len() <= READ_ANSWER_LIMIT, "{what}");
        let media = got.header("content-type").unwrap_or_default();
        assert!(media.starts_with("application/json"), "{what}: {media}");
        let page = got.json();
        assert!(
            page == answer(&mut ctx, &q).unwrap(),
            "{what}: not the original's answer"
        );
        who.assert_nothing_unreadable(&page, &what);
        let next = page["cursor"].as_str().map(String::from);
        assert_eq!(page["more"], next.is_some(), "{what}");
        out.push(page);
        match next {
            Some(cursor) => q.cursor = Some(cursor),
            None => return out,
        }
    }
}

fn list(value: &Value) -> &[Value] {
    value.as_array().expect("a list")
}

fn notes(page: &Value) -> Vec<&Value> {
    list(&page["vaults"][0]["folders"])
        .iter()
        .flat_map(|folder| list(&folder["notes"]))
        .collect()
}

fn listed(pages: &[Value]) -> Vec<String> {
    pages
        .iter()
        .flat_map(notes)
        .map(|note| note["path"].as_str().unwrap().to_string())
        .collect()
}

/// Every note an edge of a vault may end at: its derived notes, on all pages, and its
/// sources.
fn openable(whole: &[Value]) -> BTreeSet<String> {
    let mut out: BTreeSet<String> = listed(whole).into_iter().collect();
    for source in list(&whole[0]["vaults"][0]["sources"]) {
        out.insert(source["path"].as_str().unwrap().to_string());
    }
    out
}

/// No edge of `page` has an end the caller cannot open. A pointer resolves only within
/// its own vault, so an edge that left the vault would be a defect too.
fn assert_ends_open(page: &Value, vault: &str, open: &BTreeSet<String>) -> usize {
    let on_page = notes(page);
    let reefs: Vec<&Value> = list(&page["reefs"]).iter().map(|r| &r["repo"]).collect();
    let edges = list(&page["edges"]);
    for edge in edges {
        assert_eq!(edge["from"]["vault"], vault, "{edge}");
        assert!(
            on_page.iter().any(|n| n["path"] == edge["from"]["note"]),
            "{edge} starts at a note its page does not hold"
        );
        if edge["kind"] == "anchor" {
            assert!(reefs.contains(&&edge["to"]["repo"]), "{edge}");
        } else {
            assert_eq!(edge["to"]["vault"], vault, "{edge}");
            assert!(
                open.contains(edge["to"]["note"].as_str().unwrap()),
                "{edge}"
            );
        }
    }
    edges.len()
}

fn query(vault: &str, as_of: Option<&str>) -> GraphQuery {
    GraphQuery {
        vault: Some(vault.into()),
        as_of: as_of.map(String::from),
        ..GraphQuery::default()
    }
}

/// Runs git in the repository the root mirrors, and gives what it printed.
fn upstream(o: &Org, args: &[&str]) -> String {
    let out = Command::new("git")
        .args(["-c", "user.name=Test", "-c", "user.email=test@example.com"])
        .args(["-c", "commit.gpgsign=false", "-C"])
        .arg(o.root().parent().unwrap().join("up"))
        .args(args)
        .output()
        .unwrap();
    assert!(out.status.success(), "{out:?}");
    String::from_utf8(out.stdout).unwrap().trim().to_string()
}

/// Notes whose pointers name nothing the graph may draw, beside ones it may.
fn write_pointers(o: &Org) {
    o.write(
        "org",
        "guides/pointers.md",
        "# Pointers\n\n## Observations\n\n\
         - [fact] @effective[2025-01-01,2025-06-01) Half a year #stated src:[[Interview]]\n\
         - [fact] Cites nothing #stated src:[[No such source]] (2025-03-01)\n\
         \n## Relations\n\n- depends_on [[Nowhere]]\n- depends_on [[runbook]]\n\
         - depends_on [[many/n001]]\n- depends_on [[Doomed]]\n- part_of [[Dated]]\n\
         - part_of [[Dated]]\n- depends_on [[handbook]]\n",
    );
    o.write(
        "org",
        "dated.md",
        "# Dated\n\n- [fact] @effective[2025-05-31,2025-07-01) Overlaps by a day #stated\n",
    );
    o.write(
        "org",
        "doomed.md",
        "# Doomed\n\n- [fact] Here (2025-01-01)\n",
    );
}

#[test]
fn every_page_on_every_day_is_the_originals_and_its_edges_have_open_ends() {
    let o = org();
    write_pointers(&o);
    o.sync();
    let server = Server::hosted(o.root());
    let days = [
        None,
        Some("1999-12-31"),
        Some("2024-12-31"),
        Some("2025-01-01"),
        Some("2025-05-31"),
        Some("2025-06-01"),
        Some("2025-06-30T23:30:00-02:00"),
        Some("2026-02-01"),
        Some("9999-12-31"),
    ];
    let mut drawn = 0;
    for who in &CALLERS {
        let token = issue(o.root(), who.chain);
        for day in days {
            let everything = GraphQuery {
                as_of: day.map(String::from),
                ..GraphQuery::default()
            };
            let overview = pages(&o, &server, &token, who, &everything).remove(0);
            let ids: Vec<&Value> = list(&overview["vaults"]).iter().map(|v| &v["id"]).collect();
            assert_eq!(json!(ids), json!(who.reads), "{}", who.chain);
            assert_eq!(overview["edges"], json!([]));
            let mut ticks = BTreeSet::new();
            for vault in who.reads {
                let whole = pages(&o, &server, &token, who, &query(vault, day));
                let open = openable(&whole);
                for page in &whole {
                    drawn += assert_ends_open(page, vault, &open);
                }
                for tick in list(&whole[0]["ticks"]) {
                    ticks.insert(tick.as_str().unwrap().to_string());
                }
                // One folder: an edge may leave the folder, never the vault.
                let folder = GraphQuery {
                    folder: Some("guides".into()),
                    ..query(vault, day)
                };
                for page in pages(&o, &server, &token, who, &folder) {
                    assert_ends_open(&page, vault, &open);
                }
            }
            for vault in who.unreadable() {
                let q = query(vault, day);
                let got = ask(&server, &token, &q);
                assert_eq!(got.status, 404, "{} {vault} {day:?}", who.chain);
                let expected = answer(&mut who.ctx(&o), &q).unwrap_err();
                assert_eq!(got.json(), expected.to_json(), "{} {vault}", who.chain);
            }
            // The overview's time line is that of the vaults it lists together.
            assert_eq!(overview["ticks"], json!(ticks), "{} {day:?}", who.chain);
        }
    }
    assert!(drawn > 0);
}

#[test]
fn a_pointer_to_a_missing_foreign_or_deleted_note_draws_no_edge() {
    let o = org();
    write_pointers(&o);
    o.sync();
    let server = Server::hosted(o.root());
    // carol reads the vault `many/n001` is in, alice the one `runbook` is in: a pointer
    // from org still does not leave org.
    for who in [&CALLERS[0], &CALLERS[2]] {
        let token = issue(o.root(), who.chain);
        let ends = |day: Option<&str>| -> BTreeSet<String> {
            let page = pages(&o, &server, &token, who, &query("org", day)).remove(0);
            list(&page["edges"])
                .iter()
                .filter(|e| e["from"]["note"] == "guides/pointers.md")
                .map(|e| e["to"]["note"].as_str().unwrap().to_string())
                .collect()
        };
        assert_eq!(
            Vec::from_iter(ends(None)),
            [
                "dated.md",
                "doomed.md",
                "handbook.md",
                "sources/interview.md"
            ],
            "{}",
            who.chain
        );
        // Both notes hold a valid line only from the day the later one starts.
        assert!(!ends(Some("2025-05-30")).contains("dated.md"));
        assert!(ends(Some("2025-05-31")).contains("dated.md"));
        assert!(!ends(Some("2025-07-01")).contains("dated.md"));
    }
    // Each edit is indexed with no server up: a server holds its index's lease.
    drop(server);
    std::fs::remove_file(o.root().join("vaults/org/doomed.md")).unwrap();
    o.sync();
    let server = Server::hosted(o.root());
    let who = &CALLERS[0];
    let token = issue(o.root(), who.chain);
    let whole = pages(&o, &server, &token, who, &query("org", None));
    assert!(!listed(&whole).contains(&"doomed.md".to_string()));
    assert!(!whole[0]["edges"].to_string().contains("doomed.md"));
}

#[test]
fn an_anchor_is_drawn_on_the_days_its_line_is_valid() {
    let o = org();
    let head = upstream(&o, &["rev-parse", "HEAD"]);
    o.write(
        "org",
        "anchored.md",
        &format!(
            "# Anchored\n\n- [fact] @effective[2025-01-01,2025-06-01) The price is \
             code://{REPO}/src/lib.rs#L1@{head} #stated\n"
        ),
    );
    o.sync();
    let server = Server::hosted(o.root());
    let who = &CALLERS[0];
    let token = issue(o.root(), who.chain);
    for (day, drawn) in [
        (None, 1),
        (Some("2024-12-31"), 0),
        (Some("2025-01-01"), 1),
        (Some("2025-05-31"), 1),
        (Some("2025-06-01"), 0),
    ] {
        let whole = pages(&o, &server, &token, who, &query("org", day));
        let anchors: Vec<&Value> = whole
            .iter()
            .flat_map(|page| list(&page["edges"]))
            .filter(|e| e["kind"] == "anchor" && e["from"]["note"] == "anchored.md")
            .collect();
        assert_eq!(anchors.len(), drawn, "{day:?}");
        assert!(anchors.iter().all(|e| e["to"]["repo"] == REPO));
    }
}

#[test]
fn vaults_without_notes_are_listed_and_open_empty() {
    let o = org();
    let server = Server::hosted(o.root());
    // agent/narrow has no directory on disk, but alice reads it.
    let who = &CALLERS[2];
    let token = issue(o.root(), who.chain);
    for (vault, day, folder) in [
        ("agent/narrow", None, None),
        ("agent/narrow", Some("2025-03-01"), None),
        ("agent/narrow", None, Some("guides")),
        ("org", None, Some("nowhere")),
    ] {
        let q = GraphQuery {
            folder: folder.map(String::from),
            ..query(vault, day)
        };
        let all = pages(&o, &server, &token, who, &q);
        assert_eq!(all.len(), 1);
        let page = &all[0];
        assert_eq!(page["vaults"][0]["id"], vault);
        assert_eq!(page["vaults"][0]["notes"], 0);
        assert_eq!(page["vaults"][0]["folders"], json!([]));
        assert_eq!(page["edges"], json!([]));
        assert_eq!(page["ticks"], json!([]));
        assert!(page.get("cut").is_none());
    }

    // A root whose vaults hold nothing at all.
    let tmp = tempfile::tempdir().unwrap();
    let t = TestRoot::with_config(
        tmp.path().join("root"),
        "schema = 2\norganisation = \"larkspur\"\n\n[people.alice]\nteams = [\"platform\"]\n",
    );
    let lease = t.lease();
    sync_all(&t.root, &lease, &SyncOptions::default()).unwrap();
    drop(lease);
    let server = Server::hosted(t.root.dir());
    let token = issue(t.root.dir(), "person:alice");
    let alice = Caller::local(Chain::parse("person:alice").unwrap());
    let mut ctx = Ctx::open_as(t.root.clone(), Some(alice), false).unwrap();
    for day in [None, Some("2025-03-01")] {
        let q = GraphQuery {
            as_of: day.map(String::from),
            ..GraphQuery::default()
        };
        let got = ask(&server, &token, &q);
        assert_eq!(got.status, 200, "{}", got.body);
        let body = got.json();
        assert_eq!(body, answer(&mut ctx, &q).unwrap());
        assert_eq!(body.get("resolved").is_some(), day.is_some());
        assert_eq!(
            body["vaults"],
            json!([{"id": "org", "notes": 0}, {"id": "person/alice", "notes": 0},
                   {"id": "team/platform", "notes": 0}])
        );
        for key in ["reefs", "edges", "ticks"] {
            assert_eq!(body[key], json!([]), "{key}");
        }
        assert_eq!(body["more"], false);
    }
}

#[test]
fn a_page_too_large_holds_fewer_notes_and_a_note_too_large_is_cut_and_says_so() {
    let o = org();
    for i in 0..200 {
        o.write(
            "person/alice",
            &format!("t/target-{i:03}.md"),
            "# T\n\n- [fact] x\n",
        );
    }
    // Forty notes of about 20 KiB of edges each.
    let relations: String = (0..200)
        .map(|i| format!("- depends_on [[t/target-{i:03}]]\n"))
        .collect();
    for i in 0..40 {
        o.write(
            "person/alice",
            &format!("a/n{i:02}.md"),
            &format!("# N\n\n- [fact] y\n\n## Relations\n\n{relations}"),
        );
    }
    // One note whose own edges pass the limit.
    let huge: String = (0..3_000)
        .map(|i| format!("- kind_{i:04} [[t/target-{:03}]]\n", i % 200))
        .collect();
    o.write(
        "person/alice",
        "huge/one.md",
        &format!("# Huge\n\n- [fact] z\n\n## Relations\n\n{huge}"),
    );
    o.sync();
    let server = Server::hosted(o.root());
    let who = &CALLERS[2];
    let token = issue(o.root(), who.chain);
    let whole = pages(&o, &server, &token, who, &query("person/alice", None));
    let paths = listed(&whole);
    let once: BTreeSet<&String> = paths.iter().collect();
    assert_eq!(paths.len(), once.len(), "no note twice");
    // The targets, the forty, the huge one and the fixture's vendor.md.
    assert_eq!(paths.len(), 200 + 40 + 1 + 1);
    let open = openable(&whole);
    let mut from_the_forty = 0;
    let mut cut = 0;
    for page in &whole {
        assert_ends_open(page, "person/alice", &open);
        let edges = list(&page["edges"]);
        if page.get("cut").is_some() {
            cut += 1;
            assert_eq!(page["cut"], true);
            assert_eq!(listed(std::slice::from_ref(page)), ["huge/one.md"]);
            assert!(!edges.is_empty() && edges.len() < 3_000, "{}", edges.len());
        }
        from_the_forty += edges
            .iter()
            .filter(|e| e["from"]["note"].as_str().unwrap().starts_with("a/"))
            .count();
    }
    assert_eq!(cut, 1);
    assert_eq!(from_the_forty, 40 * 200, "paging loses no edge");
}

/// A list of sources too long for an answer is shortened, and the answer says so. The
/// citations of the later pages still end at notes the caller can read.
#[test]
fn a_source_list_too_long_is_cut_and_says_so() {
    let o = org();
    let sources: Vec<String> = (0..3_000)
        .map(|i| format!("sources/a-source-with-a-long-name-{i:04}.md"))
        .collect();
    for (i, path) in sources.iter().enumerate() {
        o.write(
            "person/alice",
            path,
            &format!("---\ntitle: A source with a long name {i:04}\nlayer: source\n---\n\nText.\n"),
        );
    }
    o.write(
        "person/alice",
        "zz.md",
        "# Zz\n\n- [fact] Cites the last #stated src:[[A source with a long name 2999]]\n",
    );
    o.sync();
    let server = Server::hosted(o.root());
    let who = &CALLERS[2];
    let token = issue(o.root(), who.chain);
    let whole = pages(&o, &server, &token, who, &query("person/alice", None));
    assert!(whole.len() > 1);
    let held = list(&whole[0]["vaults"][0]["sources"]);
    assert_eq!(whole[0]["cut"], true);
    assert!(!held.is_empty() && held.len() < sources.len());
    let mut cited = Vec::new();
    for page in &whole {
        for edge in list(&page["edges"]) {
            if edge["from"]["note"] == "zz.md" {
                assert_eq!(edge["to"]["vault"], "person/alice");
                cited.push(edge["to"]["note"].as_str().unwrap().to_string());
            }
        }
    }
    assert_eq!(cited, [sources.last().unwrap().clone()]);
}

#[test]
fn a_served_cursor_keeps_to_its_query_and_expires_only_with_what_it_reads() {
    let o = org();
    let who = &CALLERS[0];
    let server = Server::hosted(o.root());
    let token = issue(o.root(), who.chain);
    let whole = pages(&o, &server, &token, who, &query("person/carol", None));
    assert_eq!(whole.len(), 2);
    // A folder's own cursor pages the folder.
    let folder = GraphQuery {
        folder: Some("many".into()),
        ..query("person/carol", None)
    };
    let many = pages(&o, &server, &token, who, &folder);
    assert_eq!(many.len(), 2);
    let paths = listed(&many);
    assert_eq!(BTreeSet::from_iter(&paths).len(), 230);
    assert_eq!(paths.len(), 230);
    assert!(paths.iter().all(|path| path.starts_with("many/")));
    // `exograph ui` on the same root pages alike.
    drop(server);
    let server = Server::local(o.root(), who.chain);
    let own = server.token.clone().unwrap();
    let local = pages(&o, &server, &own, who, &query("person/carol", None));
    assert_eq!(local, whole);
    drop(server);
    let server = Server::hosted(o.root());
    let next = GraphQuery {
        cursor: whole[0]["cursor"].as_str().map(String::from),
        ..query("person/carol", None)
    };
    let mut others = vec![next.clone(); 5];
    others[0].vault = Some("org".into());
    others[1].folder = Some("many".into());
    others[2].as_of = Some("2026-01-01".into());
    others[3].vault = None;
    others[4].cursor = Some("not-a-cursor".into());
    for other in others {
        let got = ask(&server, &token, &other);
        assert_eq!(got.status, 400, "{other:?}: {}", got.body);
        let expected = answer(&mut who.ctx(&o), &other).unwrap_err();
        assert_eq!(got.json(), expected.to_json(), "{other:?}");
    }
    // The cursor outlives the server that gave it, and a change carol cannot see.
    drop(server);
    o.write("team/finance", "more.md", "# More\n\n- [fact] x #stated\n");
    o.sync();
    let server = Server::hosted(o.root());
    let got = ask(&server, &token, &next);
    assert_eq!(got.status, 200, "{}", got.body);
    assert_eq!(got.json(), whole[1]);
    drop(server);
    // A change to a vault she reads, then one to the tracked repository alone.
    let mut next = next;
    for change in ["note", "commit"] {
        if change == "note" {
            o.write("org", "more.md", "# More\n\n- [fact] x #stated\n");
        } else {
            upstream(
                &o,
                &["commit", "-q", "--allow-empty", "-m", "Move the head"],
            );
        }
        o.sync();
        let server = Server::hosted(o.root());
        let got = ask(&server, &token, &next);
        assert_eq!(got.status, 410, "{change}: {}", got.body);
        let expected = answer(&mut who.ctx(&o), &next).unwrap_err();
        assert_eq!(expected.code(), "cursor_expired", "{change}");
        assert_eq!(got.json(), expected.to_json(), "{change}");
        let again = pages(&o, &server, &token, who, &query("person/carol", None));
        next.cursor = again[0]["cursor"].as_str().map(String::from);
    }
}

#[test]
fn reefs_name_only_repositories_that_readable_notes_anchor() {
    let o = org();
    let server = Server::hosted(o.root());
    // narrow reads one vault, whose only anchor is into REPO; ELSEWHERE is org's.
    let who = &CALLERS[4];
    let token = issue(o.root(), who.chain);
    let overview = pages(&o, &server, &token, who, &GraphQuery::default()).remove(0);
    assert_eq!(overview["reefs"], json!([{"repo": REPO}]));
    assert!(!overview.to_string().contains(ELSEWHERE));
}
