use super::*;

fn trace(root: &Path, caller: &Caller, args: &Map) -> ToolResult {
    super::trace(root, caller, None, args)
}
use exo_access::{Chain, DirStore, OsRandom, credential};
use std::fs;
use std::os::unix::fs::MetadataExt;

const ORG: &str = r#"schema = 2
organisation = "example"
[people.alice]
teams = ["platform"]
[people.bob]
[agents.bot]
owner = "person:alice"
teams = ["private"]
[agents.review]
owner = "team:platform"
teams = ["platform"]
"#;

pub(super) fn root() -> PathBuf {
    use exo_access::RandomSource;
    let mut n = [0; 8];
    OsRandom.fill(&mut n).unwrap();
    let dir = std::env::temp_dir().join(format!("exo-events-{}", exo_hash::hex_encode(&n)));
    fs::create_dir(&dir).unwrap();
    fs::write(dir.join("exograph.toml"), ORG).unwrap();
    dir
}

fn caller(chain: &str) -> Caller {
    Caller::local(Chain::parse(chain).unwrap())
}

fn map(s: &str) -> Map {
    exo_json::parse(s).unwrap().as_object().unwrap().clone()
}

fn call(root: &Path, who: &str, via: &str, tool: &str, args: &str, answer: &str) {
    record(
        root,
        Some(&caller(who)),
        Some("test 1"),
        via,
        "session",
        tool,
        &map(args),
        &Ok(exo_json::parse(answer).unwrap()),
        Duration::from_millis(7),
    );
}

fn next(stream: &mut Stream) -> Event {
    match stream.next(Duration::from_millis(500)) {
        Next::Event(e) => e,
        other => panic!("expected an event, got {other:?}"),
    }
}

fn data(event: Event) -> Value {
    exo_json::parse(&event.data.unwrap()).unwrap()
}

fn open(root: &Path, query: &Map, last: Option<&str>) -> Stream {
    let mut stream = subscribe(root, &caller("person:alice"), None, query, last).unwrap();
    assert_eq!(next(&mut stream).retry, Some(1000));
    stream
}

const SEARCH: &str = r#"{"vaults":["org","team/private"],"hits":[
 {"loc":{"vault":"team/private","note":"plans.md","checksum":"x"}},
 {"loc":{"vault":"org","note":"guide.md","checksum":"x"}},
 {"loc":{"vault":"org","note":"guide.md","checksum":"x"}},
 {"loc":{"repo":"sample","path":"lib.rs","commit":"abc"}},
 {"loc":{"note":"unplaced.md","checksum":"x"}}]}"#;

#[test]
fn owner_and_chain_cuts_are_the_same_on_trace_and_stream() {
    let dir = root();
    let alice = caller("person:alice");
    let mut live = open(&dir, &Map::new(), None);
    assert!(!dir.join("index").exists());
    call(&dir, "agent:review", "http", "status", "{}", "{}");
    call(&dir, "person:bob", "stdio", "status", "{}", "{}");
    call(
        &dir,
        "agent:bot",
        "ui",
        "search",
        r#"{"query":"classified","vault":"team/*"}"#,
        SEARCH,
    );
    call(&dir, "person:alice", "ui", "status", "{}", "{}");
    call(
        &dir,
        "person:alice > agent:bot",
        "stdio",
        "status",
        "{}",
        "{}",
    );
    flush();
    let page = trace(&dir, &alice, &Map::new()).unwrap();
    let events = page["events"].as_array().unwrap();
    assert_eq!(events.len(), 2);
    assert_eq!(data(next(&mut live)), events[1]);
    assert_eq!(data(next(&mut live)), events[0]);
    let search = &events[1];
    assert_eq!(search["seq"], Value::from(3));
    assert_eq!(search["via"].as_str(), Some("ui"));
    assert_eq!(search["transport"].as_str(), Some("http"));
    assert_eq!(search["ms"].as_u64(), Some(7));
    assert_eq!(search["client"].as_str(), Some("test 1"));
    assert_eq!(search["t"].as_str().unwrap().len(), 24);
    assert_eq!(search["counts"]["hits"].as_u64(), Some(3));
    assert_eq!(search["touched"].as_array().unwrap().len(), 2);
    assert_eq!(search["touched"][0]["rank"].as_u64(), Some(1));
    assert_eq!(search["touched"][1]["rank"].as_u64(), Some(2));
    for s in [
        "plans",
        "private",
        "classified",
        "unplaced",
        "review",
        "bob",
    ] {
        assert!(!page.to_string().contains(s));
    }
    let own = map(r#"{"own":"true"}"#);
    assert_eq!(
        trace(&dir, &alice, &own).unwrap()["events"]
            .as_array()
            .unwrap()
            .len(),
        3
    );
    let bot = trace(&dir, &caller("agent:bot"), &own).unwrap();
    assert_eq!(
        bot["events"][0]["args_summary"].as_str(),
        Some("classified")
    );
    assert_eq!(bot["events"][0]["counts"]["hits"].as_u64(), Some(4));
    let delegated = trace(&dir, &caller("person:alice > agent:bot"), &own).unwrap();
    assert_eq!(delegated["events"], Value::Array(vec![events[0].clone()]));
    fs::remove_dir_all(dir).unwrap();
}

#[test]
fn pages_and_reconnect_use_the_file_cursor_even_across_hidden_calls_and_resets() {
    let dir = root();
    let alice = caller("person:alice");
    assert_eq!(
        trace(&dir, &alice, &Map::new()).unwrap().to_string(),
        r#"{"events":[]}"#
    );
    for who in ["person:alice", "person:bob", "person:alice", "person:bob"] {
        call(&dir, who, "stdio", "status", "{}", "{}");
    }
    flush();
    let first = trace(&dir, &alice, &map(r#"{"limit":"1"}"#)).unwrap();
    let newest = first["newest"].as_str().unwrap();
    let older = first["older"].as_str().unwrap();
    assert!(newest.ends_with("-4"));
    assert!(older.ends_with("-3"));
    let mut before = Map::new();
    before.insert("before", older);
    let page = trace(&dir, &alice, &before).unwrap();
    assert_eq!(page["events"][0]["seq"].as_u64(), Some(1));
    assert!(page.get("older").is_none());
    let mut live = open(&dir, &map(r#"{"from":"oldest"}"#), Some(newest));
    let mut now = open(&dir, &Map::new(), None);
    call(&dir, "agent:bot", "http", "map", "{}", "{}");
    flush();
    let event = next(&mut live);
    assert_eq!(event, next(&mut now));
    assert_eq!(data(event)["seq"].as_u64(), Some(5));
    let mut bad = open(&dir, &Map::new(), Some("bad"));
    assert_eq!(next(&mut bad).event.as_deref(), Some("reset"));
    assert_eq!(data(next(&mut bad))["seq"].as_u64(), Some(1));
    fs::remove_dir_all(dir.join("index")).unwrap();
    call(&dir, "agent:bot", "http", "read", "{}", "{}");
    flush();
    assert_eq!(next(&mut live).event.as_deref(), Some("reset"));
    assert_eq!(data(next(&mut live))["seq"].as_u64(), Some(1));
    assert_eq!(
        trace(&dir, &alice, &before).unwrap()["reset"].as_bool(),
        Some(true)
    );
    fs::remove_dir_all(dir).unwrap();
}

#[test]
fn writes_and_errors_store_no_note_text_or_root_path() {
    let dir = root();
    let bot = caller("agent:bot");
    call(
        &dir,
        "agent:bot",
        "http",
        "note_append",
        r#"{"note":"a.md","unsourced":"coconut","observations":[{"text":"walnut"}]}"#,
        r#"{"vault":"org","note":"a.md","written":[{"line_id":"abcdef012345"}],"text":"peanut"}"#,
    );
    let error = ToolError::not_found(&format!("no note at {}/notes", dir.display()));
    record(
        &dir,
        Some(&bot),
        None,
        "stdio",
        "session",
        "read",
        &map(r#"{"note":"unknown.md"}"#),
        &Err(error),
        Duration::ZERO,
    );
    flush();
    let path = dir.join("index/events-v1.rattle");
    let raw = fs::read_to_string(&path).unwrap();
    assert_eq!(fs::metadata(&path).unwrap().mode() & 0o777, 0o600);
    for marker in ["coconut", "walnut", "peanut", dir.to_str().unwrap()] {
        assert!(!raw.contains(marker));
    }
    let own = trace(&dir, &bot, &Map::new()).unwrap();
    let failed = &own["events"][0];
    assert_eq!(
        failed["error"]["message"].as_str(),
        Some("no note at <root>/notes")
    );
    assert!(failed.get("args_summary").is_none() && failed.get("subject").is_none());
    let owner = trace(&dir, &caller("person:alice"), &Map::new()).unwrap();
    let err = &owner["events"][0]["error"];
    assert_eq!(err["code"].as_str(), Some("not_found"));
    assert!(err.get("message").is_none());
    let write = &owner["events"][1];
    assert_eq!(write["counts"]["lines"].as_u64(), Some(1));
    assert_eq!(write["write"]["line_ids"][0].as_str(), Some("abcdef012345"));
    assert_eq!(write["args_summary"].as_str(), Some("org: a.md"));
    fs::remove_dir_all(dir).unwrap();
}

#[test]
fn hosted_rechecks_revocation_and_local_rechecks_the_configuration() {
    let dir = root();
    let alice = caller("person:alice");
    let mut store = DirStore::new(&dir);
    let org = exo_config::Config::load(&dir).unwrap().org;
    let issued = credential::issue(
        &mut store,
        &mut OsRandom,
        &org,
        alice.chain.clone(),
        None,
        crate::serve::now_unix(),
    )
    .unwrap();
    let mut hosted = subscribe(&dir, &alice, Some(&issued.token), &Map::new(), None).unwrap();
    assert_eq!(next(&mut hosted).retry, Some(1000));
    let mut idle = subscribe(&dir, &alice, Some(&issued.token), &Map::new(), None).unwrap();
    assert_eq!(next(&mut idle).retry, Some(1000));
    let mut local = open(&dir, &Map::new(), None);
    credential::revoke(&mut store, &issued.credential.id, crate::serve::now_unix()).unwrap();
    let refused = super::trace(&dir, &alice, Some(&issued.token), &Map::new()).unwrap_err();
    assert_eq!(refused.code, "refused");
    idle.checked = Instant::now() - RECHECK;
    assert_eq!(next(&mut idle).event.as_deref(), Some("denied"));
    fs::write(
        dir.join("exograph.toml"),
        ORG.replace("person:alice", "person:bob"),
    )
    .unwrap();
    call(&dir, "agent:bot", "http", "status", "{}", "{}");
    call(&dir, "person:alice", "http", "read", "{}", "{}");
    flush();
    assert_eq!(next(&mut hosted).event.as_deref(), Some("denied"));
    assert_eq!(hosted.next(Duration::ZERO), Next::End);
    assert_eq!(data(next(&mut local))["tool"].as_str(), Some("read"));
    assert!(subscribe(&dir, &alice, Some(&issued.token), &Map::new(), None).is_err());
    fs::remove_dir_all(dir).unwrap();
}

#[test]
fn rejects_bad_cursors_limit_and_own() {
    for id in [
        "",
        "-1",
        "Z-4",
        "A-0",
        "00--1",
        "ab-+3",
        "a-18446744073709551616",
    ] {
        assert!(Cursor::parse(id).is_none());
    }
    let dir = root();
    let who = caller("person:alice");
    for (key, v) in [
        ("own", "0"),
        ("own", "TRUE"),
        ("limit", "0"),
        ("limit", "1001"),
        ("before", "bad"),
    ] {
        let mut m = Map::new();
        m.insert(key, v);
        assert_eq!(trace(&dir, &who, &m).unwrap_err().field(), Some(key));
    }
    assert!(subscribe(&dir, &who, None, &map(r#"{"from":"bad"}"#), None).is_err());
    fs::remove_dir_all(dir).unwrap();
}

#[test]
fn a_slow_stream_gets_gap_then_the_first_remaining_call() {
    let dir = root();
    call(&dir, "person:alice", "http", "status", "{}", "{}");
    flush();
    let mut live = open(&dir, &Map::new(), None);
    let body = exo_json::parse(
        r#"{"tool":"read","ok":true,"transport":"http","ms":2,"chain":["person:alice"]}"#,
    )
    .unwrap();
    for _ in 0..1001 {
        store::enqueue(&dir, store::millis(), "same", &body);
    }
    flush();
    let gap = next(&mut live);
    assert_eq!(gap.event.as_deref(), Some("gap"));
    assert!(gap.id.unwrap().ends_with("-2"));
    assert_eq!(data(next(&mut live))["seq"].as_u64(), Some(3));
    let mut replay = open(&dir, &map(r#"{"from":"oldest"}"#), None);
    assert_eq!(data(next(&mut replay))["seq"].as_u64(), Some(1));
    assert_eq!(next(&mut replay).event.as_deref(), Some("gap"));
    fs::remove_dir_all(dir).unwrap();
}

#[test]
fn replay_restarts_from_delivery_when_access_and_generation_change() {
    let dir = root();
    let mut stream = open(&dir, &Map::new(), None);
    call(&dir, "person:alice", "http", "status", "{}", "{}");
    call(&dir, "person:alice", "http", "map", "{}", "{}");
    flush();
    assert_eq!(data(next(&mut stream))["tool"].as_str(), Some("status"));
    assert!(!stream.pending.is_empty());
    fs::remove_file(dir.join("index/events-v1.rattle")).unwrap();
    fs::write(
        dir.join("exograph.toml"),
        ORG.replace("person:alice", "person:bob"),
    )
    .unwrap();
    call(&dir, "person:alice", "http", "read", "{}", "{}");
    flush();
    stream.checked = Instant::now() - RECHECK;
    assert_eq!(next(&mut stream).event.as_deref(), Some("reset"));
    assert_eq!(data(next(&mut stream))["tool"].as_str(), Some("read"));
    fs::remove_dir_all(dir).unwrap();
}

#[test]
fn queued_calls_are_filtered_again_after_a_reach_change() {
    let dir = root();
    let mut stream = open(&dir, &Map::new(), None);
    call(&dir, "agent:bot", "http", "status", "{}", "{}");
    call(&dir, "agent:bot", "http", "map", "{}", "{}");
    call(&dir, "person:alice", "http", "read", "{}", "{}");
    flush();
    assert_eq!(data(next(&mut stream))["tool"].as_str(), Some("status"));
    assert!(!stream.pending.is_empty());
    fs::write(
        dir.join("exograph.toml"),
        ORG.replace("person:alice", "person:bob"),
    )
    .unwrap();
    stream.checked = Instant::now().checked_sub(RECHECK).unwrap();
    assert_eq!(data(next(&mut stream))["tool"].as_str(), Some("read"));
    fs::write(
        dir.join("exograph.toml"),
        ORG.replace("[people.alice]", "[people.ann]")
            .replace("person:alice", "person:ann"),
    )
    .unwrap();
    stream.beat = Instant::now().checked_sub(HEARTBEAT).unwrap();
    assert_eq!(next(&mut stream).event.as_deref(), Some("denied"));
    assert_eq!(stream.next(Duration::ZERO), Next::End);
    fs::remove_dir_all(dir).unwrap();
}

#[test]
fn links_require_both_ends_and_the_other_tools_keep_only_locations_and_counts() {
    let dir = root();
    let alice = caller("person:alice");
    call(
        &dir,
        "agent:bot",
        "http",
        "links",
        r#"{"note":"a.md"}"#,
        r#"{"edges":[
        {"from":{"vault":"org","note":"a.md","checksum":"h"},"to":{"vault":"team/private","note":"private.md","checksum":"h"}},
        {"from":{"vault":"org","note":"a.md","checksum":"h"},"to":{"repo":"sample"}}
    ]}"#,
    );
    call(
        &dir,
        "agent:bot",
        "http",
        "read",
        r#"{"note":"private.md"}"#,
        r#"{"loc":{"vault":"team/private","note":"private.md","checksum":"x"},"text":"hidden\nlines"}"#,
    );
    call(
        &dir,
        "agent:bot",
        "http",
        "history",
        r#"{"op":"search","query":"tree"}"#,
        r#"{"commits":[{"loc":{"repo":"sample","commit":"abc"}}]}"#,
    );
    call(
        &dir,
        "agent:bot",
        "http",
        "symbol",
        r#"{"name":"check"}"#,
        r#"{"symbols":[{"loc":{"repo":"sample","commit":"abc","path":"src.rs","symbol":"check"}}],"edges":[]}"#,
    );
    call(
        &dir,
        "agent:bot",
        "ui",
        "map",
        r#"{"node":"src"}"#,
        r#"{"nodes":[{"loc":{"note":"a.md","vault":"org","checksum":"x"}}]}"#,
    );
    let page = trace(&dir, &alice, &Map::new()).unwrap();
    let events = page["events"].as_array().unwrap();
    assert_eq!(events[0]["touched"][0]["note"].as_str(), Some("a.md"));
    assert_eq!(events[1]["counts"]["hits"].as_u64(), Some(1));
    assert_eq!(events[1]["counts"]["edges"].as_u64(), Some(0));
    assert_eq!(events[1]["touched"][0]["symbol"].as_str(), Some("check"));
    assert_eq!(events[2]["args_summary"].as_str(), Some("search tree"));
    assert_eq!(events[2]["touched"][0]["commit"].as_str(), Some("abc"));
    assert_eq!(events[3]["counts"]["lines"].as_u64(), Some(0));
    assert_eq!(events[4]["counts"]["edges"].as_u64(), Some(1));
    assert_eq!(events[4]["subject"]["vault"].as_str(), Some("org"));
    assert_eq!(events[4]["touched"].as_array().unwrap().len(), 2);
    assert!(!page.to_string().contains("private"));
    fs::remove_dir_all(dir).unwrap();
}

#[test]
fn summaries_and_places_are_bounded_without_capping_the_count() {
    let dir = root();
    let mut hits = Vec::new();
    for i in 0..75 {
        let loc = ObjectBuilder::new()
            .field("vault", "org")
            .field("note", format!("{i}.md"))
            .field("checksum", "h")
            .build();
        hits.push(ObjectBuilder::new().field("loc", loc).build());
    }
    let args = ObjectBuilder::new()
        .field("query", "é".repeat(201))
        .field("vault", "org")
        .into_map();
    let body = ObjectBuilder::new()
        .field("hits", Value::Array(hits))
        .build();
    let alice = caller("person:alice");
    record(
        &dir,
        Some(&alice),
        None,
        "ui",
        "s",
        "search",
        &args,
        &Ok(body),
        Duration::ZERO,
    );
    let page = trace(&dir, &alice, &map(r#"{"own":"1"}"#)).unwrap();
    let event = &page["events"][0];
    let label = event["args_summary"].as_str().unwrap();
    assert_eq!(label.chars().count(), 200);
    assert!(label.ends_with('…'));
    assert_eq!(event["touched"].as_array().unwrap().len(), 50);
    assert_eq!(event["counts"]["hits"].as_u64(), Some(75));
    fs::remove_dir_all(dir).unwrap();
}

#[test]
fn trace_paginates_by_count_even_when_larger_than_a_tool_answer() {
    let dir = root();
    let alice = caller("person:alice");
    let args = ObjectBuilder::new()
        .field("repo", "r")
        .field("path", "x".repeat(12_000))
        .into_map();
    for _ in 0..25 {
        record(
            &dir,
            Some(&alice),
            None,
            "stdio",
            "s",
            "read",
            &args,
            &Ok(Value::Object(Map::new())),
            Duration::ZERO,
        );
    }
    flush();
    let mut query = Map::new();
    query.insert("limit", "24");
    let mut next = 25;
    loop {
        let page = trace(&dir, &alice, &query).unwrap();
        let events = page["events"].as_array().unwrap();
        if next == 25 {
            assert!(page.to_string().len() > crate::ANSWER_MAX_BYTES);
            assert_eq!(events.len(), 24);
        } else {
            assert_eq!(events.len(), 1);
        }
        for event in events {
            assert_eq!(event["seq"].as_u64(), Some(next));
            next -= 1;
        }
        let Some(older) = page["older"].as_str() else {
            break;
        };
        query.insert("before", older);
    }
    assert_eq!(next, 0);
    fs::remove_dir_all(dir).unwrap();
}

#[test]
fn call_does_not_wait_for_the_recorder_lock() {
    let dir = root();
    fs::create_dir(dir.join("index")).unwrap();
    let lock = fs::File::create(dir.join("index/events-v1.lock")).unwrap();
    lock.try_lock().unwrap();
    let start = Instant::now();
    call(&dir, "agent:bot", "stdio", "status", "{}", "{}");
    assert!(start.elapsed() < Duration::from_millis(500));
    assert!(store::newest(&dir).unwrap().is_none());
    drop(lock);
    flush();
    assert_eq!(store::newest(&dir).unwrap().unwrap().seq, 1);
    fs::remove_dir_all(dir).unwrap();
}

#[test]
fn a_future_cursor_is_clamped_before_access_changes() {
    let dir = root();
    call(&dir, "person:alice", "http", "status", "{}", "{}");
    flush();
    let last = store::newest(&dir).unwrap().unwrap().id(100);
    let mut stream = open(&dir, &Map::new(), Some(&last));
    stream.fill().unwrap();
    assert!(stream.pending.is_empty());
    fs::write(
        dir.join("exograph.toml"),
        ORG.replace("person:alice", "person:bob"),
    )
    .unwrap();
    call(&dir, "person:alice", "http", "map", "{}", "{}");
    flush();
    stream.checked = Instant::now() - RECHECK;
    assert_eq!(data(next(&mut stream))["tool"].as_str(), Some("map"));
    fs::remove_dir_all(dir).unwrap();
}

#[test]
fn projection_drops_unknown_fields_even_inside_places_and_writes() {
    let dir = root();
    let viewer = Viewer::load(&dir, &caller("person:alice"), None, false).unwrap();
    let row = store::Row {
        seq: 1,
        time: 1000,
        session: r#""first""#,
        body: r#"{"chain":["person:alice"],"tool":"note_append","ok":true,"ms":1,"transport":"http",
            "subject":{"kind":"repo","repo":"sample","extra":true},
            "touched":[{"kind":"note","vault":"org","note":"a.md","extra":true}],
            "write":{"vault":"org","note":"a.md","line_ids":["abcdef012345"],"extra":true}}"#,
    };
    let event = viewer.event(&row).unwrap();
    assert_eq!(event["subject"]["repo"].as_str(), Some("sample"));
    assert_eq!(event["touched"][0]["note"].as_str(), Some("a.md"));
    assert_eq!(event["write"]["line_ids"][0].as_str(), Some("abcdef012345"));
    assert!(!event.to_string().contains("extra"));
    let hidden = row
        .body
        .replace("org", "team/private")
        .replace("abcdef012345", "one");
    let filtered = viewer
        .event(&store::Row {
            body: &hidden,
            ..row
        })
        .unwrap();
    assert!(filtered.get("write").is_none());
    assert_eq!(filtered["subject"]["repo"].as_str(), Some("sample"));
    for bad in [
        row.body.replace("abcdef012345", "one"),
        row.body
            .replace("org", "team/private")
            .replace(r#""abcdef012345""#, "7"),
        row.body.replace(r#""person:alice""#, r#""person:alice",7"#),
    ] {
        assert!(viewer.event(&store::Row { body: &bad, ..row }).is_none());
    }
    fs::remove_dir_all(dir).unwrap();
}

#[test]
fn a_new_viewer_does_not_replay_previously_filtered_calls() {
    check_filtered_tail(false, 0);
    check_filtered_tail(true, 0);
    check_filtered_tail(false, 100);
}

fn check_filtered_tail(poll_before_transfer: bool, hidden_reads: u64) {
    let dir = root();
    fs::write(
        dir.join("exograph.toml"),
        ORG.replace("person:alice", "person:bob"),
    )
    .unwrap();
    let mut stream = open(&dir, &Map::new(), None);
    call(&dir, "person:alice", "http", "status", "{}", "{}");
    // A batch over 1 MiB still consumes the hidden agent at its end.
    let args = ObjectBuilder::new()
        .field("repo", "sample")
        .field("path", "x".repeat(12_000))
        .build()
        .to_string();
    for _ in 0..hidden_reads {
        call(&dir, "person:bob", "http", "read", &args, "{}");
    }
    call(&dir, "agent:bot", "http", "map", "{}", "{}");
    flush();
    assert_eq!(data(next(&mut stream))["tool"].as_str(), Some("status"));
    // The trailing hidden row is already consumed, even for a slow viewer.
    assert!(stream.pending.is_empty());
    if poll_before_transfer {
        assert_eq!(stream.next(Duration::ZERO), Next::Idle);
    }
    let position = stream.cursor.clone();
    assert_eq!(position.as_ref().unwrap().seq, hidden_reads + 2);
    fs::write(dir.join("exograph.toml"), ORG).unwrap();
    call(&dir, "person:alice", "http", "read", "{}", "{}");
    flush();
    stream.checked = Instant::now() - RECHECK;
    let mut unread = store::read(&dir, position.as_ref()).unwrap().unwrap();
    assert_eq!(unread.lines().count(), 1);
    assert_eq!(data(next(&mut stream))["tool"].as_str(), Some("read"));
    fs::remove_dir_all(dir).unwrap();
}

#[test]
fn a_slow_read_invalidated_by_transfer_restarts_at_the_last_delivery() {
    let dir = root();
    fs::write(
        dir.join("exograph.toml"),
        ORG.replace("person:alice", "person:bob"),
    )
    .unwrap();
    let mut stream = open(&dir, &Map::new(), None);
    call(&dir, "person:alice", "http", "status", "{}", "{}");
    let args = ObjectBuilder::new()
        .field("repo", "sample")
        .field("path", "x".repeat(12_000))
        .build()
        .to_string();
    for _ in 0..100 {
        call(&dir, "person:bob", "http", "read", &args, "{}");
    }
    call(&dir, "agent:bot", "http", "map", "{}", "{}");
    flush();
    assert_eq!(data(next(&mut stream))["seq"].as_u64(), Some(1));
    assert_eq!(stream.next(Duration::ZERO), Next::Idle);
    assert_eq!(stream.cursor.as_ref().unwrap().seq, 102);
    assert_eq!(stream.delivered.as_ref().unwrap().seq, 1);

    // Finish reading under the old viewer, but let its lease expire before
    // the first frame is handed out. Avoid relying on actual disk latency.
    call(&dir, "person:alice", "http", "read", "{}", "{}");
    flush();
    stream.fill().unwrap();
    assert_eq!(stream.pending.len(), 1);
    fs::write(dir.join("exograph.toml"), ORG).unwrap();
    stream.checked = Instant::now() - RECHECK;
    assert_eq!(data(next(&mut stream))["seq"].as_u64(), Some(102));
    assert_eq!(data(next(&mut stream))["seq"].as_u64(), Some(103));
    fs::remove_dir_all(dir).unwrap();
}

#[test]
fn a_transfer_between_batches_applies_to_the_257th_row() {
    let dir = root();
    fs::write(
        dir.join("exograph.toml"),
        ORG.replace("person:alice", "person:bob"),
    )
    .unwrap();
    let mut stream = open(&dir, &Map::new(), None);
    call(&dir, "person:alice", "http", "status", "{}", "{}");
    for _ in 0..255 {
        call(&dir, "agent:bot", "http", "map", "{}", "{}");
    }
    call(&dir, "agent:bot", "http", "read", "{}", "{}");
    flush();
    assert_eq!(data(next(&mut stream))["seq"].as_u64(), Some(1));
    assert_eq!(stream.cursor.as_ref().unwrap().seq, 256);
    assert!(stream.pending.is_empty());
    fs::write(dir.join("exograph.toml"), ORG).unwrap();
    stream.checked = Instant::now() - RECHECK;
    assert_eq!(data(next(&mut stream))["seq"].as_u64(), Some(257));
    fs::remove_dir_all(dir).unwrap();
}

#[test]
fn trace_after_a_ui_call_waits_for_a_busy_writer() {
    let dir = root();
    fs::create_dir(dir.join("index")).unwrap();
    let lock = fs::File::create(dir.join("index/events-v1.lock")).unwrap();
    lock.try_lock().unwrap();
    call(&dir, "person:alice", "ui", "status", "{}", "{}");
    let release = std::thread::spawn(move || {
        std::thread::sleep(Duration::from_millis(150));
        drop(lock);
    });
    let page = trace(&dir, &caller("person:alice"), &map(r#"{"own":"1"}"#)).unwrap();
    release.join().unwrap();
    assert_eq!(page["events"][0]["tool"].as_str(), Some("status"));
    fs::remove_dir_all(dir).unwrap();
}
