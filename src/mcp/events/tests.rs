//! Tests of live activity: what a call is recorded as, who sees what of it (with the
//! parity of that cut against the MCP read path), the bounds of the event file, the
//! hub and its subscriptions, the event stream, the recording done by the tool handler
//! and the disposable-index invariant.

use std::collections::BTreeSet;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant, SystemTime};

use http_body_util::BodyExt;
use serde_json::{Value, json};

use super::record::{Recorded, cut_chars, enqueue};
use super::store::{EventStore, events_path};
use super::*;
use crate::access::{Caller, Chain};
use crate::error::Error;
use crate::mcp::server::{CallSlots, Handler, SessionCalls, Signal, mcp_tools};
use crate::mcp::{Ctx, call_tool, readable_vaults};
use crate::store::testkit::TestRoot;
use crate::store::{Root, sync_vault};

/// alice and bob; alice-assistant and alice-bot are alice's, and alice-bot is in team
/// `secret`, which alice is not; review-bot and narrow belong to team platform, and
/// narrow may reach only org and team vaults.
const ORG: &str = r#"schema = 2
organisation = "larkspur"

[people.alice]
teams = ["platform"]

[people.bob]

[agents.alice-assistant]
owner = "person:alice"

[agents.alice-bot]
owner = "person:alice"
teams = ["secret"]

[agents.review-bot]
owner = "team:platform"
teams = ["platform"]

[agents.narrow]
owner = "team:platform"
teams = ["platform"]
ceiling = ["org", "team"]
"#;

/// One note in each vault the org has, each holding a word of its own and `everyword`.
const NOTES: [(&str, &str, &str); 8] = [
    ("org", "handbook.md", "orgword"),
    ("team/platform", "oncall.md", "teamword"),
    ("team/secret", "plans.md", "secretword"),
    ("person/alice", "vendor.md", "aliceword"),
    ("person/bob", "diary.md", "bobword"),
    ("agent/alice-assistant", "scratch.md", "assistantword"),
    ("agent/alice-bot", "bot.md", "botword"),
    ("agent/review-bot", "queue.md", "reviewword"),
];

/// Every chain the org allows, one identity or two.
const CHAINS: [&str; 9] = [
    "person:alice",
    "person:bob",
    "agent:alice-assistant",
    "agent:alice-bot",
    "agent:review-bot",
    "agent:narrow",
    "person:alice > agent:alice-assistant",
    "person:alice > agent:narrow",
    "agent:review-bot > agent:narrow",
];

struct Org {
    _tmp: tempfile::TempDir,
    t: TestRoot,
}

fn org() -> Org {
    let tmp = tempfile::tempdir().unwrap();
    let t = TestRoot::with_config(tmp.path().join("root"), ORG);
    for (vault, path, word) in NOTES {
        let file = t.root.dir().join("vaults").join(vault).join(path);
        std::fs::create_dir_all(file.parent().unwrap()).unwrap();
        std::fs::write(
            &file,
            format!(
                "---\ntitle: {word}\n---\n# {word}\n\n- [fact] Holds {word} and everyword #stated\n"
            ),
        )
        .unwrap();
    }
    let lease = t.lease();
    sync_vault(&t.root, &lease).unwrap();
    Org { _tmp: tmp, t }
}

fn chain(text: &str) -> Chain {
    Chain::parse(text).unwrap()
}

fn caller(text: &str) -> Caller {
    Caller::local(chain(text))
}

fn viewer(root: &Root, text: &str) -> Viewer {
    Viewer::new(&root.config, &chain(text)).unwrap()
}

/// A call as the handler would describe it.
fn call<'a>(
    tool: &'a str,
    args: &'a Value,
    outcome: std::result::Result<&'a Value, &'a Error>,
    caller: Option<&'a Caller>,
) -> Call<'a> {
    Call {
        tool,
        args,
        outcome,
        caller,
        session: "0123456789ab",
        client: Some("test-client 1.0"),
        transport: Transport::Stdio,
        via_ui: false,
        elapsed: Duration::from_millis(7),
        finished: SystemTime::now(),
    }
}

fn note_loc(vault: &str, note: &str, line_id: &str) -> Value {
    json!({"vault": vault, "note": note, "checksum": format!("sha256:{}", "0".repeat(64)), "line_id": line_id})
}

fn code_loc(path: &str) -> Value {
    json!({"repo": "example.test/acme/app", "path": path, "commit": "a".repeat(40), "symbol": "main"})
}

/// A search answer that searched `vaults`, with a hit in each, then one in code.
fn search_answer(vaults: &[&str]) -> Value {
    let mut hits: Vec<Value> = vaults
        .iter()
        .enumerate()
        .map(|(i, v)| json!({"loc": note_loc(v, &format!("n{i}.md"), &format!("{i:012x}")), "scope": "notes", "score": 1.0}))
        .collect();
    hits.push(json!({"loc": code_loc("src/main.rs"), "scope": "code", "score": 0.5}));
    json!({"more": false, "hits": hits, "vaults": vaults})
}

fn every_vault() -> Vec<&'static str> {
    NOTES.iter().map(|(v, _, _)| *v).collect()
}

/// The vaults of the note places an event shows.
fn shown_vaults(event: &Event) -> BTreeSet<String> {
    event
        .touched
        .iter()
        .filter(|p| p.kind == PlaceKind::Note)
        .map(|p| p.vault.clone().unwrap())
        .collect()
}

fn runtime() -> tokio::runtime::Runtime {
    tokio::runtime::Builder::new_current_thread()
        .enable_all()
        .build()
        .unwrap()
}

/// Waits until the event file at `path` has given out `seq`, or panics.
fn wait_for_seq(path: &Path, seq: u64) {
    let deadline = Instant::now() + Duration::from_secs(20);
    loop {
        if let Ok(Some(store)) = EventStore::open_existing(path)
            && store.head().unwrap_or(0) >= seq
        {
            return;
        }
        assert!(
            Instant::now() < deadline,
            "the recorder did not write seq {seq}"
        );
        std::thread::sleep(Duration::from_millis(5));
    }
}

/// A recorded search by `who` that hits every vault.
fn search_by(root: &Root, who: &str) -> Recorded {
    let answer = search_answer(&every_vault());
    let args = json!({"query": "everyword"});
    let caller = caller(who);
    Recorded::of(root, &call("search", &args, Ok(&answer), Some(&caller)))
}

// ---------------------------------------------------------------------------
// Small parts
// ---------------------------------------------------------------------------

#[test]
fn times_are_rfc3339_to_the_millisecond() {
    assert_eq!(format_millis(0), "1970-01-01T00:00:00.000Z");
    assert_eq!(format_millis(1_234), "1970-01-01T00:00:01.234Z");
    assert_eq!(format_millis(1_798_000_000_007), "2026-12-23T04:26:40.007Z");
}

#[test]
fn text_is_cut_by_characters() {
    assert_eq!(cut_chars("abc", 3), "abc");
    assert_eq!(cut_chars("abcd", 3), "ab…");
    assert_eq!(cut_chars("ééééé", 4), "ééé…");
    assert_eq!(cut_chars("", 3), "");
    assert_eq!(
        cut_chars(&"x".repeat(500), SUMMARY_CHARS).chars().count(),
        SUMMARY_CHARS
    );
}

#[test]
fn cursors_read_back_and_junk_is_refused() {
    let cursor = Cursor::new("3f9a0c21b7d4e8aa", 42);
    assert_eq!(cursor.to_string(), "3f9a0c21b7d4e8aa-42");
    assert_eq!(Cursor::parse("3f9a0c21b7d4e8aa-42"), Some(cursor.clone()));
    assert_eq!(
        Cursor::parse(" 3f9a0c21b7d4e8aa-42\n"),
        Some(cursor.clone())
    );
    for junk in [
        "",
        "-",
        "42",
        "zz-1",
        "3f9a-",
        "-12",
        "3F9A-1",
        "3f9a-1x",
        "3f9a-99999999999999999999999",
    ] {
        assert_eq!(Cursor::parse(junk), None, "{junk:?}");
    }
    assert_eq!(Start::from_last_event_id(None), Start::Now);
    assert_eq!(Start::from_last_event_id(Some("  ")), Start::Now);
    assert_eq!(
        Start::from_last_event_id(Some("3f9a0c21b7d4e8aa-42")),
        Start::After(cursor)
    );
    // An id that is no cursor starts over, as from a file that is gone.
    assert_eq!(
        Start::from_last_event_id(Some("nonsense")),
        Start::After(Cursor::new("", 0))
    );
}

// ---------------------------------------------------------------------------
// What a call is recorded as
// ---------------------------------------------------------------------------

#[test]
fn a_search_is_recorded_with_its_hits_ranked_and_counted_per_vault() {
    let o = org();
    let answer = search_answer(&["org", "team/secret"]);
    let args = json!({"query": "everyword", "vault": ["org", "team/*", "team/secret"]});
    let who = caller("agent:alice-bot");
    let recorded = Recorded::of(&o.t.root, &call("search", &args, Ok(&answer), Some(&who)));
    assert!(recorded.ok);
    assert_eq!(recorded.ms, 7);
    assert_eq!(recorded.chain, Some(vec!["agent:alice-bot".to_string()]));
    let ranks: Vec<(Option<String>, Option<u32>)> = recorded
        .touched
        .iter()
        .map(|p| (p.vault.clone(), p.rank))
        .collect();
    assert_eq!(
        ranks,
        [
            (Some("org".into()), Some(1)),
            (Some("team/secret".into()), Some(2)),
            (None, Some(3)),
        ]
    );
    let tallies: Vec<(Vec<String>, u32)> = recorded
        .tallies
        .iter()
        .map(|t| (t.vaults.clone(), t.hits))
        .collect();
    assert_eq!(
        tallies,
        [
            (vec![], 1),
            (vec!["org".to_string()], 1),
            (vec!["team/secret".to_string()], 1)
        ]
    );
    let summary = recorded.summary.unwrap();
    assert_eq!(summary.text, "everyword");
    // The scope is every vault the answer says it searched, the glob's included.
    assert_eq!(summary.scope.vaults, ["org", "team/secret"]);
    assert!(!summary.scope.unknown);
}

/// The query of a search is shown only to a viewer who reads every vault the search
/// covered, whether the vaults were named, matched by a glob, or the caller's default.
#[test]
fn a_searchs_query_is_shown_only_to_who_reads_every_vault_it_covered() {
    let o = org();
    let bot = caller("agent:alice-bot");
    let summary_for = |args: &Value, outcome: std::result::Result<&Value, &Error>, who: &str| {
        let recorded = Recorded::of(&o.t.root, &call("search", args, outcome, Some(&bot)));
        viewer(&o.t.root, who)
            .view(1, &recorded)
            .unwrap()
            .args_summary
    };
    // The answer searched `team/secret`, which alice does not read.
    let covered = search_answer(&["org", "team/secret"]);
    for args in [
        json!({"query": "salary bands", "vault": "team/*"}),
        json!({"query": "salary bands", "vault": ["team/secret*"]}),
        json!({"query": "salary bands"}),
    ] {
        assert_eq!(
            summary_for(&args, Ok(&covered), "person:alice"),
            None,
            "{args}"
        );
        assert_eq!(
            summary_for(&args, Ok(&covered), "agent:alice-bot").as_deref(),
            Some("salary bands"),
            "{args}"
        );
    }
    // Only vaults alice reads: she sees the query.
    let open = search_answer(&["org", "person/alice"]);
    let args = json!({"query": "pricing", "vault": "*"});
    assert_eq!(
        summary_for(&args, Ok(&open), "person:alice").as_deref(),
        Some("pricing")
    );
    // A glob whose search failed could have covered any vault: no one sees the query.
    let failed = Error::invalid("vault", "no such vault");
    let args = json!({"query": "salary bands", "vault": "team/*"});
    for who in ["person:alice", "agent:alice-bot"] {
        assert_eq!(summary_for(&args, Err(&failed), who), None, "{who}");
    }
    // So could a failed search under the caller's default, or one whose answer lists
    // no vaults searched while notes were in scope.
    let args = json!({"query": "salary bands"});
    let no_list = json!({"more": false, "hits": []});
    for outcome in [Err(&failed), Ok(&no_list)] {
        for who in ["person:alice", "agent:alice-bot"] {
            assert_eq!(summary_for(&args, outcome, who), None, "{who}");
        }
    }
    // A failed search of code alone, or of named vaults alice reads, covered no other.
    let code = json!({"query": "fn main", "scope": ["code"]});
    let named = json!({"query": "pricing", "vault": ["org", "person/alice"]});
    for args in [code, named] {
        assert!(
            summary_for(&args, Err(&failed), "person:alice").is_some(),
            "{args}"
        );
    }
}

/// The same, with the answer of a real `search`: the owner of an agent that searched
/// a vault the owner does not read is not shown the query; the agent is.
#[test]
fn a_real_searchs_query_is_cut_by_the_vaults_it_searched() {
    let o = org();
    let bot = caller("agent:alice-bot");
    let mut ctx = Ctx::open_as(o.t.root.clone(), Some(bot.clone()), false).unwrap();
    let args = json!({"query": "everyword", "scope": ["notes"]});
    let answer = call_tool(&mut ctx, "search", &args).unwrap();
    let searched = strings_of(&answer["vaults"]);
    assert!(searched.contains(&"team/secret".to_string()), "{answer}");
    let recorded = Recorded::of(&o.t.root, &call("search", &args, Ok(&answer), Some(&bot)));
    let summary = |who: &str| {
        viewer(&o.t.root, who)
            .view(1, &recorded)
            .unwrap()
            .args_summary
    };
    assert_eq!(summary("person:alice"), None);
    assert_eq!(summary("agent:alice-bot").as_deref(), Some("everyword"));
}

fn strings_of(value: &Value) -> Vec<String> {
    value
        .as_array()
        .map(|a| {
            a.iter()
                .filter_map(Value::as_str)
                .map(str::to_string)
                .collect()
        })
        .unwrap_or_default()
}

/// A note place with no vault (no tool answers one; a hand-made body might) is shown
/// to no viewer, and neither is what was counted under it.
#[test]
fn a_note_with_no_vault_is_counted_for_no_one() {
    let o = org();
    let answer = json!({"more": false, "vaults": ["org"], "hits": [
        {"loc": {"note": "plans.md", "checksum": format!("sha256:{}", "0".repeat(64)), "line_id": "000000000001"},
         "scope": "notes", "score": 1.0},
        {"loc": note_loc("org", "handbook.md", "000000000002"), "scope": "notes", "score": 0.5}
    ]});
    let args = json!({"query": "q"});
    let alice = caller("person:alice");
    let recorded = Recorded::of(&o.t.root, &call("search", &args, Ok(&answer), Some(&alice)));
    let event = viewer(&o.t.root, "person:alice")
        .view(1, &recorded)
        .unwrap();
    assert_eq!(event.counts.unwrap().hits, Some(1));
    assert_eq!(shown_vaults(&event), BTreeSet::from(["org".to_string()]));
}

#[test]
fn a_write_is_recorded_by_its_place_and_line_ids_and_never_its_text() {
    let o = org();
    let args = json!({
        "note": "plans.md",
        "observations": [{"category": "fact", "text": "The launch code is swordfish", "provenance": "stated"}],
        "unsourced": "nothing to cite, swordfish"
    });
    let answer = json!({
        "vault": "person/alice", "note": "plans.md", "checksum": format!("sha256:{}", "1".repeat(64)),
        "write_id": "w1", "author": {"id": "abcd1234"},
        "written": [{"line": 5, "line_id": "0123456789ab"}],
        "text": ["- [fact] The launch code is swordfish #stated"]
    });
    let who = caller("person:alice");
    let recorded = Recorded::of(
        &o.t.root,
        &call("note_append", &args, Ok(&answer), Some(&who)),
    );
    assert_eq!(
        recorded.write,
        Some(Write {
            vault: "person/alice".into(),
            note: "plans.md".into(),
            line_ids: vec!["0123456789ab".into()],
        })
    );
    assert_eq!(
        recorded.summary.as_ref().unwrap().text,
        "person/alice: plans.md"
    );
    let stored = serde_json::to_string(&recorded).unwrap();
    assert!(!stored.contains("swordfish"), "{stored}");
    assert_eq!(recorded.tallies[0].lines, 1);
}

#[test]
fn a_failed_write_without_a_vault_is_placed_in_the_callers_own_vault() {
    let o = org();
    let args = json!({"note": "plans.md", "observations": []});
    let error = Error::invalid("observations", "at least one line");
    let who = caller("person:alice");
    let recorded = Recorded::of(
        &o.t.root,
        &call("note_append", &args, Err(&error), Some(&who)),
    );
    assert!(!recorded.ok);
    assert_eq!(
        recorded.subject.unwrap().vault.as_deref(),
        Some("person/alice")
    );
    assert_eq!(recorded.error.unwrap().code, "invalid_argument");
}

#[test]
fn an_error_message_is_kept_without_the_roots_place() {
    let o = org();
    let place = o.t.root.dir().join("vaults/org/x.md");
    let error = Error::not_found(format!("no note at {}", place.display()));
    let args = json!({"note": "x.md"});
    let who = caller("person:alice");
    let recorded = Recorded::of(&o.t.root, &call("read", &args, Err(&error), Some(&who)));
    let kept = recorded.error.clone().unwrap();
    assert_eq!(kept.code, "not_found");
    assert_eq!(kept.message, "no note at <root>/vaults/org/x.md");
    // A failed read that named a note and no vault has a subject and a summary no
    // one is shown, the caller included: which vault it meant is not known.
    assert_eq!(recorded.subject.as_ref().unwrap().vault, None);
    assert!(recorded.summary.as_ref().unwrap().scope.unknown);
    let own = viewer(&o.t.root, "person:alice")
        .view(1, &recorded)
        .unwrap();
    assert_eq!((own.subject, own.args_summary), (None, None));
    assert_eq!(own.error.unwrap().code, "not_found");
}

#[test]
fn links_count_each_edge_under_the_vaults_of_both_ends() {
    let o = org();
    let answer = json!({"more": false, "edges": [
        {"kind": "relation", "depth": 1, "from": note_loc("org", "a.md", "000000000001"), "to": note_loc("org", "b.md", "000000000002")},
        {"kind": "relation", "depth": 1, "from": note_loc("org", "a.md", "000000000001"), "to": note_loc("team/secret", "c.md", "000000000003")},
        {"kind": "anchor", "depth": 1, "from": note_loc("org", "a.md", "000000000001"), "to": code_loc("src/lib.rs")},
        {"kind": "package", "depth": 2, "from": code_loc("src/lib.rs"), "to": {"repo": "example.test/acme/other"}}
    ]});
    let args = json!({"note": "a.md"});
    let who = caller("agent:alice-bot");
    let recorded = Recorded::of(&o.t.root, &call("links", &args, Ok(&answer), Some(&who)));
    // The note was named without a vault; the answer's edges say which.
    assert_eq!(
        recorded.subject.as_ref().unwrap().vault.as_deref(),
        Some("org")
    );
    let edges: Vec<(Vec<String>, u32)> = recorded
        .tallies
        .iter()
        .map(|t| (t.vaults.clone(), t.edges))
        .collect();
    assert_eq!(
        edges,
        [
            (vec![], 1),
            (vec!["org".to_string()], 2),
            (vec!["org".to_string(), "team/secret".to_string()], 1),
        ]
    );
    let kinds: Vec<PlaceKind> = recorded.touched.iter().map(|p| p.kind).collect();
    assert_eq!(
        kinds,
        [
            PlaceKind::Note,
            PlaceKind::Note,
            PlaceKind::Note,
            PlaceKind::Code,
            PlaceKind::Repo
        ]
    );
}

#[test]
fn touched_places_are_bounded_and_not_repeated() {
    let o = org();
    let hits: Vec<Value> = (0..(MAX_TOUCHED + 30))
        .map(|i| json!({"loc": note_loc("org", &format!("n{}.md", i % (MAX_TOUCHED + 10)), "000000000001"), "scope": "notes", "score": 1.0}))
        .collect();
    let answer = json!({"more": false, "hits": hits});
    let args = json!({"query": "q"});
    let recorded = Recorded::of(&o.t.root, &call("search", &args, Ok(&answer), None));
    assert_eq!(recorded.touched.len(), MAX_TOUCHED);
    let distinct: BTreeSet<_> = recorded.touched.iter().map(|p| p.note.clone()).collect();
    assert_eq!(distinct.len(), MAX_TOUCHED);
    // Counts are kept in full.
    assert_eq!(recorded.tallies[0].hits as usize, MAX_TOUCHED + 30);
}

// ---------------------------------------------------------------------------
// Who sees what
// ---------------------------------------------------------------------------

#[test]
fn the_chain_rule_decides_whose_calls_a_viewer_sees() {
    let o = org();
    // (viewer, caller, seen)
    let cases = [
        ("person:alice", "person:alice", true),
        ("person:alice", "person:alice > agent:alice-assistant", true),
        // An agent alice owns, acting for itself.
        ("person:alice", "agent:alice-assistant", true),
        ("person:alice", "agent:alice-bot", true),
        // A team-owned agent is not enough, though alice is in the team.
        ("person:alice", "agent:review-bot", false),
        ("person:alice", "agent:review-bot > agent:narrow", false),
        ("person:alice", "person:bob", false),
        ("person:bob", "person:alice", false),
        ("person:bob", "agent:alice-assistant", false),
        // An agent sees the calls that start with it.
        ("agent:alice-assistant", "agent:alice-assistant", true),
        (
            "agent:alice-assistant",
            "person:alice > agent:alice-assistant",
            false,
        ),
        ("agent:review-bot", "agent:review-bot > agent:narrow", true),
        // A longer chain sees only itself.
        (
            "person:alice > agent:narrow",
            "person:alice > agent:narrow",
            true,
        ),
        ("person:alice > agent:narrow", "person:alice", false),
        (
            "person:alice > agent:narrow",
            "person:alice > agent:alice-assistant",
            false,
        ),
    ];
    for (who, by, seen) in cases {
        let recorded = search_by(&o.t.root, by);
        let shown = viewer(&o.t.root, who).view(1, &recorded);
        assert_eq!(shown.is_some(), seen, "{who} viewing a call by {by}");
    }
    // A call without a caller is nobody's.
    let answer = search_answer(&["org"]);
    let args = json!({"query": "q"});
    let anonymous = Recorded::of(&o.t.root, &call("search", &args, Ok(&answer), None));
    for who in CHAINS {
        assert!(
            viewer(&o.t.root, who).view(1, &anonymous).is_none(),
            "{who}"
        );
    }
}

#[test]
fn a_viewer_who_reaches_nothing_is_refused_as_mcp_refuses_it() {
    let o = org();
    for text in [
        "person:carol",
        "agent:ghost",
        "person:bob > agent:alice-assistant",
    ] {
        let c = chain(text);
        let viewer = Viewer::new(&o.t.root.config, &c);
        let mcp = crate::access::reach(&o.t.root.config, &c);
        assert!(viewer.is_err() && mcp.is_err(), "{text}");
        assert_eq!(viewer.unwrap_err().code(), "refused");
    }
}

#[test]
fn what_an_owned_agent_found_in_a_vault_its_owner_cannot_read_is_cut() {
    let o = org();
    let recorded = search_by(&o.t.root, "agent:alice-bot");
    let bot = viewer(&o.t.root, "agent:alice-bot")
        .view(9, &recorded)
        .unwrap();
    let alice = viewer(&o.t.root, "person:alice")
        .view(9, &recorded)
        .unwrap();
    assert!(shown_vaults(&bot).contains("team/secret"));
    assert!(!shown_vaults(&alice).contains("team/secret"));
    // Ranks are renumbered, so no gap says where the cut hit was.
    let ranks: Vec<u32> = alice.touched.iter().filter_map(|p| p.rank).collect();
    assert_eq!(ranks, (1..=ranks.len() as u32).collect::<Vec<_>>());
    // Counts add up only what alice reads.
    assert_eq!(bot.counts.unwrap().hits, Some(bot.touched.len() as u32));
    assert_eq!(alice.counts.unwrap().hits, Some(alice.touched.len() as u32));
    let text = serde_json::to_string(&alice).unwrap();
    assert!(!text.contains("secret"), "{text}");
}

#[test]
fn the_summary_and_the_write_are_shown_only_with_their_vaults() {
    let o = org();
    let args = json!({"query": "plans", "vault": ["team/secret"]});
    let answer = json!({"more": false, "hits": []});
    let bot = caller("agent:alice-bot");
    let recorded = Recorded::of(&o.t.root, &call("search", &args, Ok(&answer), Some(&bot)));
    let alice = viewer(&o.t.root, "person:alice")
        .view(1, &recorded)
        .unwrap();
    assert_eq!(alice.args_summary, None);
    // A count that found nothing in reach looks the same as one that found nothing.
    assert_eq!(alice.counts.unwrap().hits, Some(0));
    let own = viewer(&o.t.root, "agent:alice-bot")
        .view(1, &recorded)
        .unwrap();
    assert_eq!(own.args_summary.as_deref(), Some("plans"));

    let args = json!({"vault": "team/secret", "note": "plans.md", "observations": []});
    let answer = json!({"vault": "team/secret", "note": "plans.md", "checksum": "sha256:", "write_id": "w", "author": {}, "written": [{"line": 3, "line_id": "00000000000a"}]});
    let recorded = Recorded::of(
        &o.t.root,
        &call("note_append", &args, Ok(&answer), Some(&bot)),
    );
    let alice = viewer(&o.t.root, "person:alice")
        .view(2, &recorded)
        .unwrap();
    assert_eq!(
        (alice.write, alice.subject, alice.args_summary),
        (None, None, None)
    );
    assert_eq!(alice.counts.unwrap().lines, Some(0));
    let own = viewer(&o.t.root, "agent:alice-bot")
        .view(2, &recorded)
        .unwrap();
    assert_eq!(own.write.unwrap().line_ids, ["00000000000a"]);
}

#[test]
fn an_error_message_is_shown_to_the_caller_alone_and_its_code_to_its_owner() {
    let o = org();
    let error = Error::refused("agent/alice-bot may not read team/x");
    let args = json!({"note": "x.md", "vault": "org"});
    let bot = caller("agent:alice-bot");
    let recorded = Recorded::of(&o.t.root, &call("read", &args, Err(&error), Some(&bot)));
    let own = viewer(&o.t.root, "agent:alice-bot")
        .view(1, &recorded)
        .unwrap();
    let alice = viewer(&o.t.root, "person:alice")
        .view(1, &recorded)
        .unwrap();
    assert_eq!(
        own.error.unwrap().message.as_deref(),
        Some("agent/alice-bot may not read team/x")
    );
    let failure = alice.error.unwrap();
    assert_eq!((failure.code.as_str(), failure.message), ("refused", None));
    assert_eq!(alice.counts, None, "a failed call counts nothing");
}

#[test]
fn a_viewers_own_ui_calls_are_hidden_unless_asked_for_and_no_one_elses() {
    let o = org();
    let args = json!({"query": "q"});
    let answer = search_answer(&["org"]);
    let alice = caller("person:alice");
    let mut ui = call("search", &args, Ok(&answer), Some(&alice));
    ui.via_ui = true;
    let recorded = Recorded::of(&o.t.root, &ui);
    assert!(
        viewer(&o.t.root, "person:alice")
            .view(1, &recorded)
            .is_none()
    );
    let shown = viewer(&o.t.root, "person:alice")
        .with_ui_calls(true)
        .view(1, &recorded)
        .unwrap();
    assert_eq!(shown.via, Some(Via::Ui));
    // Anyone with a token can call `/api/<tool>`: an agent's calls there are on its
    // owner's stream, marked, whether or not the owner asks for its own UI calls.
    let bot = caller("agent:alice-bot");
    let mut agent = call("search", &args, Ok(&answer), Some(&bot));
    agent.via_ui = true;
    let recorded = Recorded::of(&o.t.root, &agent);
    for include in [false, true] {
        let shown = viewer(&o.t.root, "person:alice")
            .with_ui_calls(include)
            .view(1, &recorded)
            .expect("the agent's UI call is shown to its owner");
        assert_eq!(shown.via, Some(Via::Ui));
    }
}

/// The parity the issue asks for: for every chain and every vault, an event's place in
/// that vault is shown to the chain exactly when an MCP `read` of the vault's note by
/// the same chain succeeds, and exactly when the vault is among the chain's readable
/// vaults.
#[test]
fn the_cut_of_an_event_matches_what_mcp_lets_the_same_chain_read() {
    let o = org();
    for text in CHAINS {
        let who = caller(text);
        let mut ctx = Ctx::open_as(o.t.root.clone(), Some(who.clone()), false).unwrap();
        let mut mcp_reads = BTreeSet::new();
        for (vault, path, _) in NOTES {
            match call_tool(&mut ctx, "read", &json!({"note": path, "vault": vault})) {
                Ok(_) => {
                    mcp_reads.insert(vault.to_string());
                }
                Err(e) => assert!(
                    matches!(e.code(), "refused" | "not_found"),
                    "{text} reading {vault}: {e}"
                ),
            }
        }
        let listed: BTreeSet<String> = readable_vaults(&o.t.root, Some(&who))
            .iter()
            .map(|v| v.to_string())
            .filter(|v| NOTES.iter().any(|(n, _, _)| n == v))
            .collect();
        assert_eq!(
            mcp_reads, listed,
            "{text}: read and the readable list disagree"
        );

        // The chain's own call, so that only the cut decides.
        let recorded = search_by(&o.t.root, text);
        let shown = viewer(&o.t.root, text).view(1, &recorded).unwrap();
        assert_eq!(shown_vaults(&shown), mcp_reads, "{text}: the event's cut");
        let v = viewer(&o.t.root, text);
        for (vault, _, _) in NOTES {
            assert_eq!(v.reads(vault), mcp_reads.contains(vault), "{text} {vault}");
        }
        // A real search by the chain, recorded, is cut to the same vaults.
        let args = json!({"query": "everyword", "scope": ["notes"]});
        let answer = call_tool(&mut ctx, "search", &args).unwrap();
        let real = Recorded::of(&o.t.root, &call("search", &args, Ok(&answer), Some(&who)));
        let shown = viewer(&o.t.root, text).view(1, &real).unwrap();
        assert_eq!(shown_vaults(&shown), mcp_reads, "{text}: a real search");
    }
}

/// The owner's view of an owned agent's real call is cut by the owner's reach, which
/// MCP decides for the owner the same way.
#[test]
fn an_owner_sees_an_agents_real_search_cut_to_what_mcp_lets_the_owner_read() {
    let o = org();
    let bot = caller("agent:alice-bot");
    let mut ctx = Ctx::open_as(o.t.root.clone(), Some(bot.clone()), false).unwrap();
    let args = json!({"query": "everyword", "scope": ["notes"]});
    let answer = call_tool(&mut ctx, "search", &args).unwrap();
    let recorded = Recorded::of(&o.t.root, &call("search", &args, Ok(&answer), Some(&bot)));
    let alice = caller("person:alice");
    let alice_reads: BTreeSet<String> = readable_vaults(&o.t.root, Some(&alice))
        .iter()
        .map(|v| v.to_string())
        .collect();
    let bot_found: BTreeSet<String> = recorded
        .touched
        .iter()
        .filter_map(|p| p.vault.clone())
        .collect();
    assert!(bot_found.contains("team/secret"), "{bot_found:?}");
    let shown = viewer(&o.t.root, "person:alice")
        .view(1, &recorded)
        .unwrap();
    let expected: BTreeSet<String> = bot_found.intersection(&alice_reads).cloned().collect();
    assert_eq!(shown_vaults(&shown), expected);
}

// ---------------------------------------------------------------------------
// The event file
// ---------------------------------------------------------------------------

fn bare(session: &str, t_ms: i64) -> Recorded {
    Recorded {
        t_ms,
        session: session.into(),
        transport: Transport::Stdio,
        ui: false,
        tool: "status".into(),
        ok: true,
        ms: 1,
        chain: Some(vec!["person:alice".into()]),
        client: None,
        summary: None,
        tallies: Vec::new(),
        subject: None,
        touched: Vec::new(),
        write: None,
        error: None,
    }
}

fn temp_events() -> (tempfile::TempDir, PathBuf) {
    let tmp = tempfile::tempdir().unwrap();
    let path = tmp.path().join("index").join(EVENTS_FILE);
    (tmp, path)
}

#[test]
fn the_file_gives_out_seqs_in_order_and_keeps_its_epoch() {
    let (_tmp, path) = temp_events();
    let now = now_millis();
    let mut store = EventStore::open_or_create(&path).unwrap();
    assert_eq!(store.head().unwrap(), 0);
    assert_eq!(store.epoch().len(), 16);
    store
        .append(&[bare("a", now), bare("b", now)], now)
        .unwrap();
    store.append(&[bare("a", now)], now).unwrap();
    assert_eq!(store.head().unwrap(), 3);
    let rows = store.after(1, 10).unwrap();
    let seqs: Vec<u64> = rows.iter().map(|(s, _)| *s).collect();
    assert_eq!(seqs, [2, 3]);
    assert_eq!(rows[0].1.as_ref().unwrap().session, "b");
    let epoch = store.epoch().to_string();
    drop(store);
    let again = EventStore::open_existing(&path).unwrap().unwrap();
    assert_eq!(again.epoch(), epoch);
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        let mode = std::fs::metadata(&path).unwrap().permissions().mode();
        assert_eq!(mode & 0o777, 0o600);
    }
}

#[test]
fn the_file_keeps_the_newest_events_of_a_session_and_in_all_and_drops_old_ones() {
    let (_tmp, path) = temp_events();
    let now = now_millis();
    let mut store = EventStore::open_or_create(&path).unwrap();
    // Too old: pruned by the same append.
    let day = i64::try_from(KEEP.as_millis()).unwrap();
    store
        .append(
            &[bare("old", now - day - 1), bare("old", now - day + 60_000)],
            now,
        )
        .unwrap();
    assert_eq!(store.len().unwrap(), 1);

    let one: Vec<Recorded> = (0..PER_SESSION + 5).map(|_| bare("busy", now)).collect();
    store.append(&one, now).unwrap();
    let kept = store.after(0, MAX_EVENTS + 10).unwrap();
    let busy: Vec<u64> = kept
        .iter()
        .filter(|(_, r)| r.as_ref().unwrap().session == "busy")
        .map(|(s, _)| *s)
        .collect();
    assert_eq!(busy.len(), PER_SESSION);
    assert_eq!(
        *busy.last().unwrap(),
        store.head().unwrap(),
        "the newest are kept"
    );

    // Many sessions: the total is bounded too.
    let many: Vec<Recorded> = (0..MAX_EVENTS + 100)
        .map(|i| bare(&format!("s{}", i % 50), now))
        .collect();
    store.append(&many, now).unwrap();
    assert_eq!(store.len().unwrap(), MAX_EVENTS as u64);
    assert_eq!(
        store.oldest().unwrap().unwrap(),
        store.head().unwrap() - MAX_EVENTS as u64 + 1
    );
}

#[test]
fn a_damaged_or_foreign_file_is_made_again() {
    let (_tmp, path) = temp_events();
    std::fs::create_dir_all(path.parent().unwrap()).unwrap();
    std::fs::write(
        &path,
        b"this is not a database, but it is long enough to look like a header....",
    )
    .unwrap();
    assert!(EventStore::open_existing(&path).unwrap().is_none());
    let store = EventStore::open_or_create(&path).unwrap();
    assert_eq!(store.head().unwrap(), 0);
    drop(store);
    // A SQLite file of something else.
    EventStore::remove(&path).unwrap();
    let conn = rusqlite::Connection::open(&path).unwrap();
    conn.execute_batch("CREATE TABLE other (x)").unwrap();
    drop(conn);
    assert!(EventStore::open_existing(&path).unwrap().is_none());
    assert!(EventStore::open_or_create(&path).is_ok());
}

#[test]
fn an_open_file_knows_when_it_was_deleted_or_made_again() {
    let (_tmp, path) = temp_events();
    let store = EventStore::open_or_create(&path).unwrap();
    assert!(store.is_current());
    std::fs::remove_dir_all(path.parent().unwrap()).unwrap();
    assert!(!store.is_current());
    let again = EventStore::open_or_create(&path).unwrap();
    assert!(!store.is_current());
    assert!(again.is_current());
    assert_ne!(again.epoch(), store.epoch());
}

/// `flush` returns once every event handed to the recorder is in the file: what a
/// closing server waits for.
#[test]
fn flush_returns_once_every_event_handed_over_is_written() {
    let (_tmp, path) = temp_events();
    let before = dropped();
    for i in 0..2_000 {
        record_into(&path, &format!("t{i}"));
    }
    assert!(flush(Duration::from_secs(30)));
    let head = EventStore::open_existing(&path)
        .unwrap()
        .unwrap()
        .head()
        .unwrap();
    // Other tests share the recorder and may drop events too: what this file lacks
    // is at most what the process dropped meanwhile.
    assert!(head + (dropped() - before) >= 2_000, "{head} written");
    assert!(head > 0);
}

/// Recording into a root that was deleted makes `index/` under no new root: the root
/// stays gone.
#[test]
fn a_deleted_root_is_not_made_again_by_recording() {
    let tmp = tempfile::tempdir().unwrap();
    let root = tmp.path().join("root");
    let path = root.join("index").join(EVENTS_FILE);
    assert!(EventStore::open_or_create(&path).is_err());
    assert!(!root.exists(), "recording made {}", root.display());
    std::fs::create_dir(&root).unwrap();
    assert!(EventStore::open_or_create(&path).is_ok());
}

/// Only a recorder makes the file, whole: a reader that finds none, or no `index/`,
/// finds none and makes nothing.
#[test]
fn a_reader_never_makes_the_file() {
    let (_tmp, path) = temp_events();
    assert!(EventStore::open_existing(&path).unwrap().is_none());
    std::fs::create_dir_all(path.parent().unwrap()).unwrap();
    assert!(EventStore::open_existing(&path).unwrap().is_none());
    assert!(!path.exists(), "a reader made {}", path.display());
    let hub = EventHub::at(path.clone());
    assert_eq!(hub.newest().unwrap(), None);
    assert!(hub.replay(&alice(), None, 10).unwrap().items.is_empty());
    assert!(!path.exists());
}

// ---------------------------------------------------------------------------
// The hub
// ---------------------------------------------------------------------------

/// An event by person:alice, through the recorder thread, into the file at `path`.
fn record_into(path: &Path, tool: &str) {
    let mut recorded = bare("hub-test", now_millis());
    recorded.tool = tool.into();
    enqueue(path.to_path_buf(), recorded);
}

fn alice() -> Viewer {
    let config = crate::store::Config::parse(ORG).unwrap();
    Viewer::new(&config, &chain("person:alice")).unwrap()
}

/// The next item within `within`, or panics.
async fn next_item(sub: &mut Subscription, within: Duration) -> Item {
    match tokio::time::timeout(within, sub.next()).await {
        Ok(Some(Ok(item))) => item,
        Ok(other) => panic!("the subscription ended: {other:?}"),
        Err(_) => panic!("no item within {within:?}"),
    }
}

fn tool_of(item: &Item) -> &str {
    match item {
        Item::Event { event, .. } => &event.tool,
        other => panic!("not an event: {other:?}"),
    }
}

#[test]
fn a_subscription_started_before_any_file_gets_the_first_events() {
    let (_tmp, path) = temp_events();
    let hub = EventHub::at(path.clone());
    runtime().block_on(async {
        let mut sub = hub.subscribe(alice(), Start::Now).unwrap();
        // Nothing yet, and no file: the first read finds nothing.
        assert!(
            tokio::time::timeout(Duration::from_millis(100), sub.next())
                .await
                .is_err()
        );
        record_into(&path, "search");
        record_into(&path, "read");
        let first = next_item(&mut sub, Duration::from_secs(10)).await;
        assert_eq!(tool_of(&first), "search");
        let second = next_item(&mut sub, Duration::from_secs(10)).await;
        assert_eq!(tool_of(&second), "read");
        assert_eq!(second.cursor().seq(), 2);
        assert_eq!(sub.cursor(), Some(second.cursor().clone()));
    });
}

#[test]
fn now_starts_after_what_is_recorded_and_a_cursor_resumes_after_it() {
    let (_tmp, path) = temp_events();
    record_into(&path, "one");
    record_into(&path, "two");
    wait_for_seq(&path, 2);
    let hub = EventHub::at(path.clone());
    runtime().block_on(async {
        let mut live = hub.subscribe(alice(), Start::Now).unwrap();
        assert!(
            tokio::time::timeout(Duration::from_millis(100), live.next())
                .await
                .is_err()
        );
        record_into(&path, "three");
        let item = next_item(&mut live, Duration::from_secs(10)).await;
        assert_eq!(tool_of(&item), "three");

        let epoch = item.cursor().epoch().to_string();
        let mut resumed = hub
            .subscribe(alice(), Start::After(Cursor::new(&epoch, 1)))
            .unwrap();
        let tools = [
            tool_of(&next_item(&mut resumed, Duration::from_secs(10)).await).to_string(),
            tool_of(&next_item(&mut resumed, Duration::from_secs(10)).await).to_string(),
        ];
        assert_eq!(tools, ["two", "three"]);

        // A seq past the head of this file skips nothing that comes later.
        let mut ahead = hub
            .subscribe(alice(), Start::After(Cursor::new(&epoch, 999)))
            .unwrap();
        assert!(
            tokio::time::timeout(Duration::from_millis(100), ahead.next())
                .await
                .is_err()
        );
        record_into(&path, "four");
        assert_eq!(
            tool_of(&next_item(&mut ahead, Duration::from_secs(10)).await),
            "four"
        );
    });
}

/// `Now` is where the file was when the subscription was made, not when it is first
/// read: an event recorded in between is delivered.
#[test]
fn now_is_fixed_when_subscribing_not_at_the_first_read() {
    let (_tmp, path) = temp_events();
    record_into(&path, "before");
    wait_for_seq(&path, 1);
    let hub = EventHub::at(path.clone());
    let mut sub = hub.subscribe(alice(), Start::Now).unwrap();
    record_into(&path, "between");
    wait_for_seq(&path, 2);
    runtime().block_on(async {
        let item = next_item(&mut sub, Duration::from_secs(10)).await;
        assert_eq!(tool_of(&item), "between");
        assert_eq!(item.cursor().seq(), 2);
    });
    // With no file yet, whatever file comes is read from its start.
    let (_tmp, path) = temp_events();
    let hub = EventHub::at(path.clone());
    let mut sub = hub.subscribe(alice(), Start::Now).unwrap();
    record_into(&path, "first");
    wait_for_seq(&path, 1);
    runtime().block_on(async {
        let item = next_item(&mut sub, Duration::from_secs(10)).await;
        assert_eq!(tool_of(&item), "first");
    });
}

/// `recent` pages newest first over what the viewer may see: calls the viewer may not
/// see do not count against `limit`, and `older` is where the next page starts.
#[test]
fn recent_pages_back_over_what_the_viewer_sees_alone() {
    let (_tmp, path) = temp_events();
    let now = now_millis();
    let by = |who: &str, tool: &str| {
        let mut r = bare("hub-test", now);
        r.chain = Some(vec![who.to_string()]);
        r.tool = tool.into();
        r
    };
    let events = [
        by("person:bob", "b1"),
        by("person:alice", "a1"),
        by("person:bob", "b2"),
        by("person:alice", "a2"),
        by("person:alice", "a3"),
        by("person:alice", "a4"),
    ];
    let mut store = EventStore::open_or_create(&path).unwrap();
    store.append(&events, now).unwrap();
    let epoch = store.epoch().to_string();
    let hub = EventHub::at(path.clone());
    let config = crate::store::Config::parse(ORG).unwrap();
    let bob = Viewer::new(&config, &chain("person:bob")).unwrap();
    let tools = |page: &Recent| {
        page.events
            .iter()
            .map(|e| e.tool.clone())
            .collect::<Vec<_>>()
    };

    // Bob's newest is seq 3, under three of alice's: still a full page of one.
    let page = hub.recent(&bob, None, 1).unwrap();
    assert_eq!(tools(&page), ["b2"]);
    assert_eq!(page.older, Some(Cursor::new(&epoch, 3)));
    assert_eq!(page.newest, Some(Cursor::new(&epoch, 6)));
    let rest = hub.recent(&bob, page.older.as_ref(), 10).unwrap();
    assert_eq!(tools(&rest), ["b1"]);
    assert_eq!(rest.older, None);

    let page = hub.recent(&alice(), None, 3).unwrap();
    assert_eq!(tools(&page), ["a4", "a3", "a2"]);
    let rest = hub.recent(&alice(), page.older.as_ref(), 3).unwrap();
    assert_eq!(tools(&rest), ["a1"]);
    assert_eq!(rest.older, None);
    // A cursor of a file that is gone pages the new one, from its newest.
    let reset = hub
        .recent(&alice(), Some(&Cursor::new("0000000000000000", 4)), 1)
        .unwrap();
    assert!(reset.reset);
    assert_eq!(tools(&reset), ["a4"]);
}

#[test]
fn replay_pages_through_what_is_kept() {
    let (_tmp, path) = temp_events();
    for i in 0..5 {
        record_into(&path, &format!("t{i}"));
    }
    wait_for_seq(&path, 5);
    let hub = EventHub::at(path.clone());
    let first = hub.replay(&alice(), None, 3).unwrap();
    assert!(first.more);
    let tools: Vec<&str> = first.items.iter().map(tool_of).collect();
    assert_eq!(tools, ["t0", "t1", "t2"]);
    let rest = hub.replay(&alice(), first.cursor.as_ref(), 3).unwrap();
    assert!(!rest.more);
    let tools: Vec<&str> = rest.items.iter().map(tool_of).collect();
    assert_eq!(tools, ["t3", "t4"]);
    assert_eq!(hub.newest().unwrap(), rest.cursor);
    // Bob sees none of alice's calls, and the cursor still moves past them.
    let config = crate::store::Config::parse(ORG).unwrap();
    let bob = Viewer::new(&config, &chain("person:bob")).unwrap();
    let none = hub.replay(&bob, None, 10).unwrap();
    assert!(none.items.is_empty());
    assert_eq!(none.cursor, rest.cursor);
}

#[test]
fn a_file_made_anew_resets_a_subscriber_and_pruned_events_are_a_gap() {
    let (_tmp, path) = temp_events();
    record_into(&path, "before");
    wait_for_seq(&path, 1);
    let hub = EventHub::at(path.clone());
    runtime().block_on(async {
        let mut sub = hub.subscribe(alice(), Start::Oldest).unwrap();
        let before = next_item(&mut sub, Duration::from_secs(10)).await;
        assert_eq!(tool_of(&before), "before");
        // `rm -rf index/` under a running server.
        std::fs::remove_dir_all(path.parent().unwrap()).unwrap();
        record_into(&path, "after");
        let reset = next_item(&mut sub, Duration::from_secs(10)).await;
        let Item::Reset { cursor } = &reset else {
            panic!("expected a reset, got {reset:?}");
        };
        assert_ne!(cursor.epoch(), before.cursor().epoch());
        let after = next_item(&mut sub, Duration::from_secs(10)).await;
        assert_eq!(tool_of(&after), "after");
        assert_eq!(after.cursor().seq(), 1);
    });

    // A subscriber whose cursor was pruned past is told so.
    let mut store = EventStore::open_or_create(&path).unwrap();
    let epoch = store.epoch().to_string();
    let now = now_millis();
    let flood: Vec<Recorded> = (0..PER_SESSION + 10)
        .map(|_| bare("hub-test", now))
        .collect();
    store.append(&flood, now).unwrap();
    let replay = hub
        .replay(&alice(), Some(&Cursor::new(&epoch, 1)), 5)
        .unwrap();
    let Item::Gap { cursor } = &replay.items[0] else {
        panic!("expected a gap, got {:?}", replay.items[0]);
    };
    assert_eq!(cursor.seq(), store.oldest().unwrap().unwrap() - 1);
    // A cursor of a file that is gone starts over from the oldest event kept.
    let replay = hub
        .replay(&alice(), Some(&Cursor::new("0000000000000000", 7)), 5)
        .unwrap();
    assert!(matches!(replay.items[0], Item::Reset { .. }));
}

/// A stream whose cursor was pruned past while it was open says so with a `gap` frame
/// whose id is the cursor reading goes on from, then goes on with the events kept.
#[test]
fn a_stream_tells_of_pruned_events_with_a_gap_frame() {
    let (_tmp, path) = temp_events();
    record_into(&path, "seen");
    wait_for_seq(&path, 1);
    let epoch = EventStore::open_existing(&path)
        .unwrap()
        .unwrap()
        .epoch()
        .to_string();
    let hub = EventHub::at(path.clone());
    runtime().block_on(async {
        let mut stream = sse::SseStream::new(hub.subscribe(alice(), Start::Now).unwrap());
        let opening = stream.next_frame().await.unwrap();
        assert!(opening.starts_with(b"retry: "));
        // Ten more events of one session than it keeps: seqs 2 to 11 are pruned at once.
        let mut store = EventStore::open_or_create(&path).unwrap();
        let now = now_millis();
        let flood: Vec<Recorded> = (0..PER_SESSION + 10).map(|_| bare("flood", now)).collect();
        store.append(&flood, now).unwrap();
        assert_eq!(store.after(1, 1).unwrap()[0].0, 12);
        let frame = tokio::time::timeout(Duration::from_secs(10), stream.next_frame())
            .await
            .expect("a frame in time")
            .unwrap();
        assert_eq!(
            String::from_utf8(frame.to_vec()).unwrap(),
            format!("id: {epoch}-11\nevent: gap\ndata: {{\"cursor\":\"{epoch}-11\"}}\n\n")
        );
        let frame = tokio::time::timeout(Duration::from_secs(10), stream.next_frame())
            .await
            .expect("a frame in time")
            .unwrap();
        let text = String::from_utf8(frame.to_vec()).unwrap();
        assert!(
            text.starts_with(&format!("id: {epoch}-12\nevent: call\n")),
            "{text}"
        );
    });
}

/// A cursor at `seq` 0 (an empty file, or a reset) is resumed like any other: events
/// pruned before the first read are a gap.
#[test]
fn events_pruned_past_a_cursor_at_zero_are_a_gap() {
    let (_tmp, path) = temp_events();
    let mut store = EventStore::open_or_create(&path).unwrap();
    let epoch = store.epoch().to_string();
    let hub = EventHub::at(path.clone());
    let mut sub = hub.subscribe(alice(), Start::Now).unwrap();
    let now = now_millis();
    let flood: Vec<Recorded> = (0..PER_SESSION + 10).map(|_| bare("flood", now)).collect();
    store.append(&flood, now).unwrap();
    runtime().block_on(async {
        let first = next_item(&mut sub, Duration::from_secs(10)).await;
        assert_eq!(
            first,
            Item::Gap {
                cursor: Cursor::new(&epoch, 10)
            }
        );
        assert_eq!(
            next_item(&mut sub, Duration::from_secs(10))
                .await
                .cursor()
                .seq(),
            11
        );
    });
    let replay = hub
        .replay(&alice(), Some(&Cursor::new(&epoch, 0)), 1)
        .unwrap();
    assert_eq!(
        replay.items[0],
        Item::Gap {
            cursor: Cursor::new(&epoch, 10)
        }
    );
}

/// Pruning a session's oldest event (or one past `KEEP`) leaves a hole between kept
/// events; a reader that goes past one is told of a gap there, not only before its
/// first row.
#[test]
fn a_hole_pruned_inside_what_is_kept_is_a_gap() {
    let (_tmp, path) = temp_events();
    let mut store = EventStore::open_or_create(&path).unwrap();
    let epoch = store.epoch().to_string();
    let now = now_millis();
    // seq 2 is session `busy`'s first event, 1 and 3 to 5 another session's. Then
    // `busy` goes past its bound, and its oldest, seq 2, is pruned.
    let mut events = vec![bare("other", now), bare("busy", now)];
    events.extend((0..3).map(|_| bare("other", now)));
    store.append(&events, now).unwrap();
    let flood: Vec<Recorded> = (0..PER_SESSION).map(|_| bare("busy", now)).collect();
    store.append(&flood, now).unwrap();
    // `busy`'s first event, seq 2, is gone; 1 and 3 are kept.
    let kept: Vec<u64> = store.after(0, 4).unwrap().iter().map(|(s, _)| *s).collect();
    assert_eq!(kept, [1, 3, 4, 5]);
    let hub = EventHub::at(path.clone());
    let replay = hub
        .replay(&alice(), Some(&Cursor::new(&epoch, 0)), 3)
        .unwrap();
    let cursors: Vec<String> = replay
        .items
        .iter()
        .map(|item| match item {
            Item::Gap { cursor } => format!("gap {}", cursor.seq()),
            other => other.cursor().seq().to_string(),
        })
        .collect();
    assert_eq!(cursors, ["1", "gap 2", "3", "4"]);
}

/// What a subscription queued is handed out only while the viewer it was cut for is
/// at most `RECHECK` old: past that the viewer is asked for again, and a viewer who
/// changed gets the queue cut again, one who may no longer watch gets nothing more.
#[test]
fn queued_events_are_cut_again_for_a_viewer_who_changed_or_withheld() {
    use std::sync::atomic::AtomicU8;
    let (_tmp, path) = temp_events();
    let now = now_millis();
    let mut ui = bare("hub-test", now);
    ui.tool = "from-the-ui".into();
    ui.ui = true;
    let mut events = vec![bare("hub-test", now), ui, bare("hub-test", now)];
    events[0].tool = "first".into();
    events[2].tool = "last".into();
    EventStore::open_or_create(&path)
        .unwrap()
        .append(&events, now)
        .unwrap();
    let hub = EventHub::at(path.clone());
    // 0: alice with her UI calls; 1: without them; 2: refused.
    let state = Arc::new(AtomicU8::new(0));
    let source = {
        let state = state.clone();
        move || match state.load(Ordering::SeqCst) {
            0 => Ok(alice().with_ui_calls(true)),
            1 => Ok(alice()),
            _ => Err(Error::refused("the credential was revoked")),
        }
    };
    runtime().block_on(async {
        let mut sub = hub.subscribe(source.clone(), Start::Oldest).unwrap();
        let first = next_item(&mut sub, Duration::from_secs(10)).await;
        assert_eq!(tool_of(&first), "first");
        // The other two are queued, cut with her UI calls. She turns them off.
        state.store(1, Ordering::SeqCst);
        tokio::time::sleep(hub::RECHECK + Duration::from_millis(100)).await;
        let next = next_item(&mut sub, Duration::from_secs(10)).await;
        assert_eq!(tool_of(&next), "last", "the queue was not cut again");
        assert_eq!(next.cursor().seq(), 3);

        // Revoked while events are queued: none of them is handed out.
        state.store(0, Ordering::SeqCst);
        let mut sub = hub.subscribe(source, Start::Oldest).unwrap();
        assert_eq!(
            tool_of(&next_item(&mut sub, Duration::from_secs(10)).await),
            "first"
        );
        state.store(2, Ordering::SeqCst);
        tokio::time::sleep(hub::RECHECK + Duration::from_millis(100)).await;
        match tokio::time::timeout(Duration::from_secs(10), sub.next()).await {
            Ok(Some(Err(e))) => assert_eq!(e.code(), "refused"),
            other => panic!("expected the refusal, got {other:?}"),
        }
        assert!(sub.next().await.is_none());
    });
}

/// A reach that narrows while events are queued (alice leaves the platform team): the
/// queued events are cut again to the vaults she reads now.
#[test]
fn queued_events_are_cut_again_for_a_narrowed_reach() {
    use std::sync::atomic::AtomicU8;
    let (_tmp, path) = temp_events();
    let now = now_millis();
    let mut found = bare("hub-test", now);
    found.tool = "read".into();
    found.subject = Some(Place::note(
        Some("team/platform".into()),
        "oncall.md".into(),
        None,
    ));
    let mut first = bare("hub-test", now);
    first.tool = "first".into();
    EventStore::open_or_create(&path)
        .unwrap()
        .append(&[first, found], now)
        .unwrap();
    let before = crate::store::Config::parse(ORG).unwrap();
    let after = crate::store::Config::parse(
        &ORG.replace("[people.alice]\nteams = [\"platform\"]", "[people.alice]"),
    )
    .unwrap();
    let state = Arc::new(AtomicU8::new(0));
    let source = {
        let state = state.clone();
        move || {
            let config = if state.load(Ordering::SeqCst) == 0 {
                &before
            } else {
                &after
            };
            Viewer::new(config, &chain("person:alice"))
        }
    };
    let hub = EventHub::at(path.clone());
    runtime().block_on(async {
        let mut sub = hub.subscribe(source, Start::Oldest).unwrap();
        assert_eq!(
            tool_of(&next_item(&mut sub, Duration::from_secs(10)).await),
            "first"
        );
        // Queued with its place in team/platform; then she leaves the team.
        state.store(1, Ordering::SeqCst);
        tokio::time::sleep(hub::RECHECK + Duration::from_millis(100)).await;
        let Item::Event { event, .. } = next_item(&mut sub, Duration::from_secs(10)).await else {
            panic!("expected the read");
        };
        assert_eq!(event.tool, "read");
        assert_eq!(
            event.subject, None,
            "the queued event kept a place she no longer reads"
        );
    });
}

#[test]
fn a_viewer_who_may_no_longer_watch_ends_the_subscription() {
    let (_tmp, path) = temp_events();
    let hub = EventHub::at(path.clone());
    let allowed = Arc::new(AtomicBool::new(true));
    let flag = allowed.clone();
    let source = move || {
        if flag.load(Ordering::SeqCst) {
            Ok(alice())
        } else {
            Err(Error::refused("the credential was revoked"))
        }
    };
    runtime().block_on(async {
        let mut sub = hub.subscribe(source, Start::Now).unwrap();
        record_into(&path, "seen");
        assert_eq!(
            tool_of(&next_item(&mut sub, Duration::from_secs(10)).await),
            "seen"
        );
        allowed.store(false, Ordering::SeqCst);
        record_into(&path, "unseen");
        match tokio::time::timeout(Duration::from_secs(10), sub.next()).await {
            Ok(Some(Err(e))) => assert_eq!(e.code(), "refused"),
            other => panic!("expected the refusal, got {other:?}"),
        }
        assert!(sub.next().await.is_none());
    });
}

// ---------------------------------------------------------------------------
// The event stream
// ---------------------------------------------------------------------------

#[test]
fn frames_follow_the_event_stream_format() {
    let o = org();
    let recorded = search_by(&o.t.root, "person:alice");
    let event = viewer(&o.t.root, "person:alice")
        .view(42, &recorded)
        .unwrap();
    let cursor = Cursor::new("3f9a0c21b7d4e8aa", 42);
    let text = String::from_utf8(sse::event_frame(&event, &cursor).to_vec()).unwrap();
    let lines: Vec<&str> = text.split('\n').collect();
    assert_eq!(lines[0], "id: 3f9a0c21b7d4e8aa-42");
    assert_eq!(lines[1], "event: call");
    let data: Event = serde_json::from_str(lines[2].strip_prefix("data: ").unwrap()).unwrap();
    assert_eq!(data, event);
    assert_eq!(&lines[3..], ["", ""]);
    let reset = sse::item_frame(&Item::Reset {
        cursor: Cursor::new("51c2", 0),
    });
    assert_eq!(
        &reset[..],
        b"id: 51c2-0\nevent: reset\ndata: {\"cursor\":\"51c2-0\"}\n\n"
    );
    let gap = sse::item_frame(&Item::Gap {
        cursor: Cursor::new("51c2", 9),
    });
    assert_eq!(
        &gap[..],
        b"id: 51c2-9\nevent: gap\ndata: {\"cursor\":\"51c2-9\"}\n\n"
    );
    assert_eq!(&sse::heartbeat()[..], b": heartbeat\n\n");
    assert!(sse::opening().starts_with(b"retry: 1000\n"));
    let end = String::from_utf8(sse::end_frame(&Error::refused("gone")).to_vec()).unwrap();
    assert!(end.starts_with("event: denied\ndata: {"), "{end}");
    let end = String::from_utf8(sse::end_frame(&Error::internal("disk")).to_vec()).unwrap();
    assert!(end.starts_with("event: error\n"), "{end}");
}

/// Reads frames of `body` as text until `until` says stop, or panics after `within`.
async fn read_body(
    body: &mut sse::SseBody,
    within: Duration,
    mut until: impl FnMut(&str) -> bool,
) -> Vec<String> {
    let mut frames = Vec::new();
    let deadline = tokio::time::Instant::now() + within;
    loop {
        let frame = tokio::time::timeout_at(deadline, body.frame())
            .await
            .expect("a frame in time");
        let Some(frame) = frame else {
            return frames;
        };
        let data = frame.unwrap().into_data().unwrap();
        let text = String::from_utf8(data.to_vec()).unwrap();
        let stop = until(&text);
        frames.push(text);
        if stop {
            return frames;
        }
    }
}

#[test]
fn the_body_streams_events_and_heartbeats_and_ends_when_the_viewer_is_refused() {
    let (_tmp, path) = temp_events();
    let hub = EventHub::at(path.clone());
    let allowed = Arc::new(AtomicBool::new(true));
    let flag = allowed.clone();
    let source = move || {
        if flag.load(Ordering::SeqCst) {
            Ok(alice())
        } else {
            Err(Error::refused("the person left"))
        }
    };
    runtime().block_on(async {
        let stream = sse::SseStream::new(hub.subscribe(source, Start::Now).unwrap())
            .with_heartbeat(Duration::from_millis(150));
        let response = sse::response(sse::SseBody::new(stream));
        assert_eq!(
            response.headers()[http::header::CONTENT_TYPE],
            sse::CONTENT_TYPE
        );
        assert_eq!(response.headers()[http::header::CACHE_CONTROL], "no-store");
        let mut body = response.into_body();
        let opening = read_body(&mut body, Duration::from_secs(5), |_| true).await;
        assert!(opening[0].starts_with("retry: "));
        record_into(&path, "search");
        let frames = read_body(&mut body, Duration::from_secs(10), |f| {
            f.contains("event: call")
        })
        .await;
        let call = frames.last().unwrap();
        assert!(
            call.starts_with("id: ") && call.contains("\"tool\":\"search\""),
            "{call}"
        );
        let frames = read_body(&mut body, Duration::from_secs(10), |f| {
            f == ": heartbeat\n\n"
        })
        .await;
        assert_eq!(frames.last().unwrap(), ": heartbeat\n\n");
        allowed.store(false, Ordering::SeqCst);
        let frames = read_body(&mut body, Duration::from_secs(10), |_| false).await;
        assert!(
            frames.last().unwrap().starts_with("event: denied\n"),
            "{frames:?}"
        );
        use hyper::body::Body as _;
        assert!(body.is_end_stream());
    });
}

/// Heartbeat timers cut `next` short again and again while events flow; none is lost
/// or repeated.
#[test]
fn a_stream_loses_no_event_to_its_heartbeat_timer() {
    let (_tmp, path) = temp_events();
    let hub = EventHub::at(path.clone());
    const N: usize = 300;
    runtime().block_on(async {
        let mut stream = sse::SseStream::new(hub.subscribe(alice(), Start::Oldest).unwrap())
            .with_heartbeat(Duration::from_millis(10));
        let writer_path = path.clone();
        let writer = std::thread::spawn(move || {
            for i in 0..N {
                record_into(&writer_path, &format!("t{i}"));
                if i % 7 == 0 {
                    std::thread::sleep(Duration::from_millis(3));
                }
            }
        });
        let mut seen = Vec::new();
        let deadline = tokio::time::Instant::now() + Duration::from_secs(30);
        while seen.len() < N {
            let frame = tokio::time::timeout_at(deadline, stream.next_frame())
                .await
                .expect("frames in time")
                .expect("the stream goes on");
            let text = String::from_utf8(frame.to_vec()).unwrap();
            if let Some(data) = text.lines().find_map(|l| l.strip_prefix("data: "))
                && text.contains("event: call")
            {
                let event: Event = serde_json::from_str(data).unwrap();
                seen.push(event.tool);
            }
        }
        writer.join().unwrap();
        let expected: Vec<String> = (0..N).map(|i| format!("t{i}")).collect();
        assert_eq!(seen, expected);
    });
}

// ---------------------------------------------------------------------------
// Recording by the tool handler, and the disposable index
// ---------------------------------------------------------------------------

fn handler_for(root: &Root, who: &str) -> Handler {
    let ctx = Ctx::open_as(root.clone(), Some(caller(who)), false).unwrap();
    Handler {
        shared: Arc::new(Mutex::new(ctx)),
        root: root.clone(),
        tools: Arc::new(mcp_tools().unwrap()),
        signal: Arc::new(Signal::default()),
        running: Arc::default(),
        base: None,
        slots: Arc::new(CallSlots::default()),
        calls: Arc::new(SessionCalls::stdio()),
        announced: Arc::default(),
    }
}

async fn run(handler: &Handler, tool: &str, args: Value) -> crate::error::Result<Value> {
    handler
        .run(tool.into(), args, None, None, std::future::pending())
        .await
}

/// Every call `Handler::run` runs is recorded and reaches a subscriber of its owner,
/// cut, and none reaches anyone else. Not timed here: this test binary's recorder
/// thread is shared by every test, some of which flood it or lock its files on
/// purpose. The 500 ms budget is timed in `tests/live_events.rs`, whose servers are
/// processes of their own.
#[test]
fn every_call_the_handler_runs_reaches_its_owner_and_no_one_else() {
    let o = org();
    let hub = EventHub::open(&o.t.root);
    let handler = handler_for(&o.t.root, "agent:alice-bot");
    runtime().block_on(async {
        let mut sub = hub
            .subscribe(viewer(&o.t.root, "person:alice"), Start::Now)
            .unwrap();
        let mut bob = hub
            .subscribe(viewer(&o.t.root, "person:bob"), Start::Now)
            .unwrap();
        let mut last = None;
        let calls = [
            (
                "search",
                json!({"query": "everyword", "scope": ["notes"]}),
                true,
            ),
            ("read", json!({"note": "handbook.md", "vault": "org"}), true),
            (
                "read",
                json!({"note": "diary.md", "vault": "person/bob"}),
                false,
            ),
            (
                "links",
                json!({"note": "handbook.md", "vault": "org"}),
                true,
            ),
            ("status", json!({}), true),
            ("no_such_tool", json!({}), false),
        ];
        for (tool, args, ok) in calls {
            let answered = run(&handler, tool, args).await;
            assert_eq!(answered.is_ok(), ok, "{tool}: {answered:?}");
            let item = next_item(&mut sub, Duration::from_secs(30)).await;
            let Item::Event { event, cursor } = item else {
                panic!("{item:?}");
            };
            last = Some(cursor);
            assert_eq!((event.tool.as_str(), event.ok), (tool, ok));
            assert_eq!(event.transport, Transport::Stdio);
            assert_eq!(event.chain, Some(vec!["agent:alice-bot".to_string()]));
            if tool == "search" {
                let vaults = shown_vaults(&event);
                assert!(
                    vaults.contains("org") && !vaults.contains("team/secret"),
                    "{vaults:?}"
                );
            }
        }
        // Bob, subscribed before the first call, reads past every one of them (his
        // cursor reaches alice's last) and is shown none.
        let deadline = tokio::time::Instant::now() + Duration::from_secs(30);
        while bob.cursor() != last {
            assert!(tokio::time::Instant::now() < deadline, "bob read nothing");
            if let Ok(item) = tokio::time::timeout(Duration::from_millis(100), bob.next()).await {
                panic!("bob was shown {item:?}");
            }
        }
    });
}

/// Every file under `dir`, with its bytes.
fn snapshot(dir: &Path) -> Vec<(PathBuf, Vec<u8>)> {
    let mut out = Vec::new();
    let mut pending = vec![dir.to_path_buf()];
    while let Some(d) = pending.pop() {
        for entry in std::fs::read_dir(&d).unwrap().flatten() {
            let path = entry.path();
            if entry.file_type().unwrap().is_dir() {
                pending.push(path);
            } else {
                out.push((
                    path.strip_prefix(dir).unwrap().to_path_buf(),
                    std::fs::read(&path).unwrap(),
                ));
            }
        }
    }
    out.sort();
    out
}

/// The standing test, for live activity: recording touches nothing but its own file
/// under `index/`, and deleting the index (events included) and building it again
/// loses no vault data and gives the same answers.
#[test]
fn deleting_the_index_loses_live_history_only() {
    let o = org();
    let root = &o.t.root;
    let path = events_path(root);
    let handler = handler_for(root, "person:alice");
    let vaults = root.dir().join("vaults");
    let read_args = json!({"note": "handbook.md", "vault": "org"});
    let search_args = json!({"query": "everyword", "scope": ["notes"]});
    let before = snapshot(&vaults);
    let (answer_read, answer_search) = runtime().block_on(async {
        let read = run(&handler, "read", read_args.clone()).await.unwrap();
        let search = run(&handler, "search", search_args.clone()).await.unwrap();
        (read, search)
    });
    wait_for_seq(&path, 2);
    assert_eq!(
        snapshot(&vaults),
        before,
        "recording reads did not touch a vault"
    );

    // A write: its event records the new line ids, never the text.
    let written = runtime().block_on(async {
        run(
            &handler,
            "note_append",
            json!({"note": "launch.md", "title": "Launch", "observations": [
                {"category": "decision", "text": "The launch word is pelican", "provenance": "stated",
                 "unsourced": "said in the meeting"}
            ]}),
        )
        .await
        .unwrap()
    });
    wait_for_seq(&path, 3);
    let store = EventStore::open_existing(&path).unwrap().unwrap();
    let epoch = store.epoch().to_string();
    let rows = store.after(0, 10).unwrap();
    let write = rows[2].1.as_ref().unwrap().write.clone().unwrap();
    assert_eq!(
        write.line_ids,
        [written["written"][0]["line_id"].as_str().unwrap()]
    );
    drop(store);
    let file = std::fs::read(&path).unwrap();
    let wal = std::fs::read(path.with_extension("sqlite-wal")).unwrap_or_default();
    for bytes in [&file, &wal] {
        assert!(
            !bytes.windows(7).any(|w| w == b"pelican"),
            "the event file holds no note text"
        );
    }

    let vault_data = snapshot(&vaults);
    std::fs::remove_dir_all(root.index_dir()).unwrap();
    let lease = o.t.lease();
    sync_vault(root, &lease).unwrap();
    drop(lease);
    assert_eq!(snapshot(&vaults), vault_data, "no vault data was lost");
    assert!(!path.exists(), "live history went with the index");

    // The same answers from the rebuilt index.
    let hub = EventHub::open(root);
    let handler = handler_for(root, "person:alice");
    runtime().block_on(async {
        let mut sub = hub
            .subscribe(
                viewer(root, "person:alice"),
                Start::After(Cursor::new(&epoch, 3)),
            )
            .unwrap();
        assert_eq!(run(&handler, "read", read_args).await.unwrap(), answer_read);
        let search = run(&handler, "search", search_args).await.unwrap();
        let hit_notes = |answer: &Value| -> BTreeSet<String> {
            answer["hits"]
                .as_array()
                .unwrap()
                .iter()
                .map(|h| format!("{}/{}", h["loc"]["vault"], h["loc"]["note"]))
                .collect()
        };
        assert_eq!(hit_notes(&search), hit_notes(&answer_search));
        // A subscriber at a cursor of the deleted file starts over.
        let first = next_item(&mut sub, Duration::from_secs(10)).await;
        assert!(matches!(first, Item::Reset { .. }), "{first:?}");
        assert_eq!(
            tool_of(&next_item(&mut sub, Duration::from_secs(10)).await),
            "read"
        );
    });
}

/// A call never waits on the event file: while another connection holds the file's
/// write lock, recording returns at once, and the events land once the lock is gone.
#[test]
fn recording_does_not_wait_while_the_file_is_locked() {
    let o = org();
    let root = &o.t.root;
    let path = events_path(root);
    // The file exists, and another connection takes its write lock.
    EventStore::open_or_create(&path).unwrap();
    let locker = rusqlite::Connection::open(&path).unwrap();
    locker.execute_batch("BEGIN IMMEDIATE").unwrap();
    let answer = search_answer(&["org"]);
    let args = json!({"query": "q"});
    let alice = caller("person:alice");
    let started = Instant::now();
    for _ in 0..200 {
        record(root, &call("search", &args, Ok(&answer), Some(&alice)));
    }
    let spent = started.elapsed();
    // Far below the recorder's busy timeout (`store::BUSY`), which a waiting call
    // would have spent.
    assert!(spent < Duration::from_secs(1), "200 calls waited {spent:?}");
    assert_eq!(
        EventStore::open_existing(&path)
            .unwrap()
            .unwrap()
            .head()
            .unwrap(),
        0
    );
    locker.execute_batch("COMMIT").unwrap();
    wait_for_seq(&path, 200);
}
