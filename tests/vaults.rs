//! Several vaults in one root (contract 7.2, 7.3 and 7.6): every vault is indexed into
//! the one catalog, every read stays inside the caller's reach, and a vault outside it
//! looks exactly like one that does not exist.
//!
//! The organisation is the one of `eval/compare/facts.py`: people alice and bob; agents
//! juno and review-bot owned by team platform, alice-assistant owned by alice; team
//! platform holds alice, juno and review-bot.

use exograph::access::{Caller, Chain};
use exograph::mcp::{Ctx, call_tool};
use exograph::store::testkit::TestRoot;
use exograph::store::{Catalog, Root, sync_vault};
use exograph::vault::{self, Vaults};
use serde_json::{Value, json};

const ORG: &str = r#"schema = 2
organisation = "larkspur"

[people.alice]
teams = ["platform"]

[people.bob]

[agents.alice-assistant]
owner = "person:alice"

[agents.review-bot]
owner = "team:platform"
teams = ["platform"]

[agents.juno]
owner = "team:platform"
teams = ["platform"]
"#;

/// One note per vault, each with a word no other note holds, and one path that two
/// vaults alice reads both hold.
const NOTES: [(&str, &str, &str); 7] = [
    (
        "org",
        "handbook.md",
        "Handbook\n\n- [fact] Deploys happen on Thursday orgword #stated\n",
    ),
    (
        "team/platform",
        "teams/oncall.md",
        "Platform on-call\n\n- [fact] The rotation hands over every Monday teamword #stated\n",
    ),
    (
        "person/alice",
        "people/vendor.md",
        "Vendor contract\n\n- [fact] The Halcyon contract renews on 2027-01-31 aliceword #stated\n",
    ),
    (
        "person/bob",
        "diary.md",
        "Diary\n\n- [fact] Bob likes tea bobword #stated\n",
    ),
    (
        "agent/juno",
        "agents/juno-plan.md",
        "Juno plan\n\n- [plan] The next triage pass covers cJSON junoword #stated\n",
    ),
    (
        "person/alice",
        "shared.md",
        "Shared\n\n- [fact] Alice's copy sharedword #stated\n",
    ),
    (
        "team/platform",
        "shared.md",
        "Shared\n\n- [fact] The team's copy sharedword #stated\n",
    ),
];

/// What alice reads: org, her team, her own vault, and the vaults of the agents she
/// or her team owns, whether or not they hold anything yet (contract 7.3).
const ALICE_READS: [&str; 6] = [
    "agent/alice-assistant",
    "agent/juno",
    "agent/review-bot",
    "org",
    "person/alice",
    "team/platform",
];

fn write(root: &Root, vault: &str, path: &str, body: &str) {
    let file = root.dir().join("vaults").join(vault).join(path);
    std::fs::create_dir_all(file.parent().unwrap()).unwrap();
    let title = body.lines().next().unwrap();
    std::fs::write(&file, format!("---\ntitle: {title}\n---\n# {body}")).unwrap();
}

struct Org {
    _tmp: tempfile::TempDir,
    t: TestRoot,
}

fn org() -> Org {
    let tmp = tempfile::tempdir().unwrap();
    let t = TestRoot::with_config(tmp.path().join("root"), ORG);
    for (vault, path, body) in NOTES {
        write(&t.root, vault, path, body);
    }
    let lease = t.lease();
    sync_vault(&t.root, &lease).unwrap();
    Org { _tmp: tmp, t }
}

fn caller(chain: &str) -> Caller {
    Caller::local(Chain::parse(chain).unwrap())
}

fn session(t: &TestRoot, chain: &str) -> Ctx {
    Ctx::open_as(t.root.clone(), Some(caller(chain)), false).unwrap()
}

fn ok(ctx: &mut Ctx, tool: &str, args: Value) -> Value {
    call_tool(ctx, tool, &args).unwrap_or_else(|e| panic!("{tool} {args}: {e}"))
}

fn err(ctx: &mut Ctx, tool: &str, args: Value) -> exograph::Error {
    match call_tool(ctx, tool, &args) {
        Ok(v) => panic!("{tool} {args} answered: {v}"),
        Err(e) => e,
    }
}

/// The vaults of the note hits of a search for `word`.
fn hit_vaults(ctx: &mut Ctx, word: &str) -> Vec<String> {
    let found = ok(ctx, "search", json!({"query": word, "scope": ["notes"]}));
    found["hits"]
        .as_array()
        .unwrap()
        .iter()
        .map(|h| h["loc"]["vault"].as_str().unwrap().to_string())
        .collect()
}

fn strings(value: &Value) -> Vec<String> {
    value
        .as_array()
        .unwrap()
        .iter()
        .map(|v| v.as_str().unwrap().to_string())
        .collect()
}

#[test]
fn every_vault_is_indexed_into_one_catalog_in_vault_and_path_order() {
    let o = org();
    let catalog = Catalog::open_ro(&o.t.root).unwrap();
    let rows: Vec<(i64, String, String)> = catalog
        .conn
        .prepare("SELECT id, vault, path FROM note ORDER BY id")
        .unwrap()
        .query_map([], |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?)))
        .unwrap()
        .collect::<rusqlite::Result<_>>()
        .unwrap();
    let keys: Vec<(&str, &str)> = rows
        .iter()
        .map(|(_, v, p)| (v.as_str(), p.as_str()))
        .collect();
    assert_eq!(
        keys,
        [
            ("agent/juno", "agents/juno-plan.md"),
            ("org", "handbook.md"),
            ("person/alice", "people/vendor.md"),
            ("person/alice", "shared.md"),
            ("person/bob", "diary.md"),
            ("team/platform", "shared.md"),
            ("team/platform", "teams/oncall.md"),
        ]
    );
    assert_eq!(
        rows.iter().map(|r| r.0).collect::<Vec<_>>(),
        (1..=7).collect::<Vec<i64>>()
    );
    // Rebuilding gives the same rows (contract rules 2 and 3).
    let dump = |c: &Catalog| -> Vec<String> {
        c.conn
            .prepare("SELECT id || ' ' || vault || ' ' || path || ' ' || hex(checksum) FROM note UNION ALL SELECT note_id || ' ' || line || ' ' || line_id FROM obs ORDER BY 1")
            .unwrap()
            .query_map([], |r| r.get(0))
            .unwrap()
            .collect::<rusqlite::Result<_>>()
            .unwrap()
    };
    let before = dump(&catalog);
    drop(catalog);
    let lease = o.t.lease();
    sync_vault(&o.t.root, &lease).unwrap();
    drop(lease);
    assert_eq!(dump(&Catalog::open_ro(&o.t.root).unwrap()), before);

    // Each vault's counts are kept apart.
    let catalog = Catalog::open_ro(&o.t.root).unwrap();
    let stats = vault::vault_stats_by_vault(&catalog.conn).unwrap();
    assert_eq!(stats["person/alice"].notes, 2);
    assert_eq!(stats["org"].lines, 1);
}

#[test]
fn search_stays_inside_the_reach_and_names_the_vaults_it_searched() {
    let o = org();
    let mut alice = session(&o.t, "person:alice");
    let mut bob = session(&o.t, "person:bob");

    let found = ok(&mut alice, "search", json!({"query": "teamword"}));
    assert_eq!(strings(&found["vaults"]), ALICE_READS);
    assert_eq!(found["hits"][0]["loc"]["vault"], "team/platform");
    // An observation line says who wrote it, at concise too.
    assert_eq!(found["hits"][0]["by"]["kind"], "unknown");

    // Bob reads org and his own vault, and nothing else is searched or named.
    for word in ["teamword", "aliceword", "junoword"] {
        assert!(hit_vaults(&mut bob, word).is_empty(), "{word}");
    }
    assert_eq!(hit_vaults(&mut bob, "orgword"), ["org"]);
    assert_eq!(hit_vaults(&mut bob, "bobword"), ["person/bob"]);
    let found = ok(&mut bob, "search", json!({"query": "teamword"}));
    assert_eq!(strings(&found["vaults"]), ["org", "person/bob"]);
    assert!(!found.to_string().contains("team/platform"));

    // `vault` narrows the search; a pattern that matches only vaults out of reach
    // matches nothing, as one that matches no vault at all does.
    assert_eq!(
        hit_vaults(&mut alice, "sharedword"),
        ["person/alice", "team/platform"]
    );
    let only_team = ok(
        &mut alice,
        "search",
        json!({"query": "sharedword", "vault": ["team/*"]}),
    );
    assert_eq!(strings(&only_team["vaults"]), ["team/platform"]);
    assert_eq!(only_team["hits"].as_array().unwrap().len(), 1);
    let hidden = ok(
        &mut bob,
        "search",
        json!({"query": "aliceword", "vault": ["person/alice"]}),
    );
    let missing = ok(
        &mut bob,
        "search",
        json!({"query": "aliceword", "vault": ["person/zed"]}),
    );
    assert_eq!(hidden, missing);
    assert_eq!(hidden["vaults"], json!([]));

    // `vault` is a dash for code and commits.
    let skipped = ok(
        &mut alice,
        "search",
        json!({"query": "x", "scope": ["notes", "commits"], "vault": ["org"]}),
    );
    assert_eq!(
        skipped["skipped"],
        json!([{"scope": "commits", "filter": "vault"}])
    );
}

/// The partial matches of a `words` query that found nothing whole come from the
/// vaults the caller reads and from no other: a line out of reach never answers, even
/// when it holds more of the words (decision D2, search fallback).
#[test]
fn partial_matches_stay_inside_the_reach() {
    let o = org();
    let mut alice = session(&o.t, "person:alice");
    let mut bob = session(&o.t, "person:bob");
    // alice's vendor line holds "halcyon contract renews"; bob's diary holds "bob" and
    // "likes" and "tea"; no note holds all six.
    let query = json!({"query": "halcyon contract renews bob likes tea", "scope": ["notes"]});
    let found = ok(&mut alice, "search", query.clone());
    assert_eq!(found["match"], "partial", "{found}");
    assert_eq!(found["hits"][0]["loc"]["vault"], "person/alice");
    assert_eq!(found["hits"][0]["matched"], 3);
    assert!(!found.to_string().contains("person/bob"), "{found}");

    let found = ok(&mut bob, "search", query.clone());
    assert_eq!(found["match"], "partial", "{found}");
    assert_eq!(found["hits"][0]["loc"]["vault"], "person/bob");
    assert!(!found.to_string().contains("person/alice"), "{found}");
    assert_eq!(strings(&found["vaults"]), ["org", "person/bob"]);
    // Only out of reach, the words find nothing at all.
    let found = ok(
        &mut bob,
        "search",
        json!({"query": "halcyon contract renews zzz", "scope": ["notes"]}),
    );
    assert_eq!(found["hits"], json!([]), "{found}");
    assert!(found.get("match").is_none());
}

#[test]
fn a_vault_out_of_reach_reads_as_one_that_does_not_exist() {
    let o = org();
    let mut alice = session(&o.t, "person:alice");
    let mut bob = session(&o.t, "person:bob");
    let mut juno = session(&o.t, "agent:juno");

    // Alice reads her team's vault and the vault of an agent her team owns.
    let oncall = ok(
        &mut alice,
        "read",
        json!({"vault": "team/platform", "note": "teams/oncall.md"}),
    );
    assert!(oncall["text"].as_str().unwrap().contains("Monday"));
    assert_eq!(oncall["loc"]["vault"], "team/platform");
    let plan = ok(&mut alice, "read", json!({"note": "Juno plan"}));
    assert_eq!(plan["loc"]["vault"], "agent/juno");

    // Bob reads neither, and juno acting as itself does not read alice's vault. The
    // answer is not_found, worded as for a vault that does not exist.
    for (who, vault, note) in [
        ("bob", "team/platform", "teams/oncall.md"),
        ("bob", "agent/juno", "agents/juno-plan.md"),
        ("juno", "person/alice", "people/vendor.md"),
    ] {
        let ctx = if who == "bob" { &mut bob } else { &mut juno };
        let hidden = err(ctx, "read", json!({"vault": vault, "note": note}));
        assert_eq!(hidden.code(), "not_found", "{hidden}");
        let missing = err(ctx, "read", json!({"vault": "person/zed", "note": note}));
        assert_eq!(
            hidden.to_string().replace(vault, "person/zed"),
            missing.to_string()
        );
        // Without `vault`: by path and by title, nothing names the vault.
        let by_path = err(ctx, "read", json!({"note": note}));
        assert_eq!(by_path.code(), "not_found");
        assert!(!by_path.to_string().contains(vault), "{by_path}");
    }
    let by_title = err(&mut bob, "read", json!({"note": "Platform on-call"}));
    assert_eq!(by_title.code(), "not_found");
    let nothing = err(&mut bob, "read", json!({"note": "No such title"}));
    assert_eq!(
        by_title
            .to_string()
            .replace("Platform on-call", "No such title"),
        nothing.to_string()
    );

    // `links` the same way.
    let hidden = err(
        &mut bob,
        "links",
        json!({"vault": "team/platform", "note": "teams/oncall.md"}),
    );
    assert_eq!(hidden.code(), "not_found");
    let links = ok(
        &mut alice,
        "links",
        json!({"vault": "team/platform", "note": "teams/oncall.md"}),
    );
    assert_eq!(strings(&links["vaults"]), ALICE_READS);

    // A read answer names the vaults the note was looked for in.
    let read = ok(&mut bob, "read", json!({"note": "handbook.md"}));
    assert_eq!(strings(&read["vaults"]), ["org", "person/bob"]);
}

#[test]
fn a_path_in_two_readable_vaults_is_ambiguous_until_a_vault_is_given() {
    let o = org();
    let mut alice = session(&o.t, "person:alice");
    let e = err(&mut alice, "read", json!({"note": "shared.md"}));
    assert_eq!(e.code(), "ambiguous", "{e}");
    let body = e.to_json();
    let vaults: Vec<&str> = body["error"]["candidates"]
        .as_array()
        .unwrap()
        .iter()
        .map(|c| c["vault"].as_str().unwrap())
        .collect();
    assert_eq!(vaults, ["person/alice", "team/platform"]);
    let mine = ok(
        &mut alice,
        "read",
        json!({"vault": "person/alice", "note": "shared.md"}),
    );
    assert!(mine["text"].as_str().unwrap().contains("Alice's copy"));
    let e = err(&mut alice, "links", json!({"note": "Shared"}));
    assert_eq!(e.code(), "ambiguous");

    // Bob reads neither copy: for him the path names no note.
    let mut bob = session(&o.t, "person:bob");
    assert_eq!(
        err(&mut bob, "read", json!({"note": "shared.md"})).code(),
        "not_found"
    );
    // Juno, as itself, reads only the team's copy, which is then the note.
    let mut juno = session(&o.t, "agent:juno");
    let only = ok(&mut juno, "read", json!({"note": "shared.md"}));
    assert_eq!(only["loc"]["vault"], "team/platform");
}

#[test]
fn note_append_writes_to_the_chains_own_vault_and_refuses_outside_the_write_reach() {
    let o = org();
    // Alice's default is her private vault.
    let mut alice = Ctx::open_as(o.t.root.clone(), Some(caller("person:alice")), true).unwrap();
    let written = ok(
        &mut alice,
        "note_append",
        json!({"note": "todo.md", "title": "Todo",
               "observations": [{"category": "fact", "text": "Call the vendor", "provenance": "stated", "unsourced": "said in a test"}]}),
    );
    assert_eq!(written["vault"], "person/alice");
    assert!(o.t.root.dir().join("vaults/person/alice/todo.md").is_file());
    drop(alice);

    // An agent acting as itself writes to its own vault, which is made with git init
    // the first time.
    let fresh = o.t.root.dir().join("vaults/agent/review-bot");
    assert!(!fresh.exists());
    let mut bot = Ctx::open_as(o.t.root.clone(), Some(caller("agent:review-bot")), true).unwrap();
    let written = ok(
        &mut bot,
        "note_append",
        json!({"note": "queue.md", "title": "Queue",
               "observations": [{"category": "fact", "text": "Review LARK-212", "provenance": "stated", "unsourced": "said in a test"}]}),
    );
    assert_eq!(written["vault"], "agent/review-bot");
    assert!(
        fresh.join(".git").is_dir(),
        "a new vault is a git working tree"
    );
    assert!(fresh.join("queue.md").is_file());
    // The catalog shows it at once, to the bot and to the people who read it.
    let read = ok(
        &mut bot,
        "read",
        json!({"note": "queue.md", "verbosity": "detailed"}),
    );
    assert_eq!(read["loc"]["vault"], "agent/review-bot");
    drop(bot);

    // Bob may not write to alice's vault, nor to a team he is not in: refused, worded
    // as for a vault that does not exist.
    let mut bob = session(&o.t, "person:bob");
    let call = |vault: &str| {
        json!({"vault": vault, "note": "x.md", "title": "X",
               "observations": [{"category": "fact", "text": "x", "provenance": "stated", "unsourced": "test"}]})
    };
    for vault in ["person/alice", "team/platform", "agent/juno"] {
        let e = err(&mut bob, "note_append", call(vault));
        assert_eq!(e.code(), "refused", "{vault}: {e}");
        let ghost = err(&mut bob, "note_append", call("team/ghost"));
        assert_eq!(
            e.to_string().replace(vault, "team/ghost"),
            ghost.to_string()
        );
    }
    assert!(!o.t.root.dir().join("vaults/team/ghost").exists());
    // An owner reads its agents' vaults and does not write them.
    let mut alice = session(&o.t, "person:alice");
    assert_eq!(
        err(&mut alice, "note_append", call("agent/juno")).code(),
        "refused"
    );
    // Bob's own vault is his to write.
    let mut bob = Ctx::open_as(o.t.root.clone(), Some(caller("person:bob")), true).unwrap();
    assert_eq!(
        ok(&mut bob, "note_append", call("person/bob"))["vault"],
        "person/bob"
    );
}

#[test]
fn the_write_log_names_the_vault_written_and_the_vault_of_each_note_read() {
    let o = org();
    let mut alice = Ctx::open_as(
        o.t.root.clone(),
        Some(caller(
            "person:alice > agent:alice-assistant > agent:review-bot",
        )),
        true,
    )
    .unwrap();
    ok(&mut alice, "read", json!({"note": "teams/oncall.md"}));
    let checksum =
        ok(&mut alice, "read", json!({"note": "handbook.md"}))["loc"]["checksum"].clone();
    let written = ok(
        &mut alice,
        "note_append",
        json!({"vault": "org", "note": "handbook.md",
               "expected_checksum": checksum,
               "observations": [{"category": "fact", "text": "The fix for LARK-212 passed code review", "provenance": "stated", "unsourced": "test"}],
               "verbosity": "detailed"}),
    );
    assert_eq!(written["vault"], "org");
    assert_eq!(
        strings(&written["author"]["chain"]),
        ["person:alice", "agent:alice-assistant", "agent:review-bot"]
    );
    assert_eq!(
        written["author"]["owners"]["agent:review-bot"],
        "team:platform"
    );
    let notes = &written["served"]["notes"];
    let read: Vec<(&str, &str)> = notes
        .as_array()
        .unwrap()
        .iter()
        .map(|n| (n["vault"].as_str().unwrap(), n["path"].as_str().unwrap()))
        .collect();
    assert_eq!(
        read,
        [("team/platform", "teams/oncall.md"), ("org", "handbook.md")]
    );
    let logs = o.t.root.dir().join("vaults/org/.exograph/writes");
    let month = std::fs::read_dir(&logs)
        .unwrap()
        .next()
        .unwrap()
        .unwrap()
        .path();
    let file = std::fs::read_dir(month)
        .unwrap()
        .next()
        .unwrap()
        .unwrap()
        .path();
    let entry: Value = serde_json::from_str(
        std::fs::read_to_string(file)
            .unwrap()
            .lines()
            .next()
            .unwrap(),
    )
    .unwrap();
    assert_eq!(entry["vault"], "org");
    // bob reads org and not the team's vault, so org's log, which he can read on disk,
    // names only the org note and counts the other (contract 7.5).
    assert_eq!(entry["served"]["notes"], json!([notes[1]]));
    assert_eq!(entry["served"]["redacted"], 1);
    // The team's note is named in the team's own log, which only its readers read,
    // with the write it belongs to and its place in the read-set.
    let team = o.t.root.dir().join("vaults/team/platform/.exograph/writes");
    let month = std::fs::read_dir(&team)
        .unwrap()
        .next()
        .unwrap()
        .unwrap()
        .path();
    let file = std::fs::read_dir(month)
        .unwrap()
        .next()
        .unwrap()
        .unwrap()
        .path();
    let read: Value = serde_json::from_str(std::fs::read_to_string(file).unwrap().trim()).unwrap();
    assert_eq!(read["write"], written["write_id"]);
    assert_eq!(read["vault"], "org");
    assert_eq!(
        read["notes"],
        json!([{"path": "teams/oncall.md", "checksum": notes[0]["checksum"], "at": 0}])
    );
    drop(alice);

    // The evidence edge to the team's note shows to alice and is left out for bob,
    // who does not read the team's vault: he sees the line and not what it rested on.
    let edges = |ctx: &mut Ctx| -> Vec<String> {
        let links = ok(
            ctx,
            "links",
            json!({"vault": "org", "note": "handbook.md", "kind": ["evidence"]}),
        );
        links["edges"]
            .as_array()
            .unwrap()
            .iter()
            .map(|e| format!("{}", e["to"]["vault"]))
            .collect()
    };
    let mut alice = session(&o.t, "person:alice");
    assert!(edges(&mut alice).contains(&"\"team/platform\"".to_string()));
    let mut bob = session(&o.t, "person:bob");
    let seen = edges(&mut bob);
    assert!(
        !seen.iter().any(|v| v.contains("team/platform")),
        "{seen:?}"
    );
    // The line itself, and who wrote it with whom answering for the agent.
    let read = ok(
        &mut bob,
        "read",
        json!({"note": "handbook.md", "verbosity": "detailed"}),
    );
    let line = read["lines"]
        .as_array()
        .unwrap()
        .iter()
        .find(|l| l["author"]["actor"] == "agent:review-bot")
        .expect("the line written for alice");
    assert_eq!(
        line["author"]["owners"]["agent:review-bot"],
        "team:platform"
    );
    // The author filter matches any agent of the chain.
    let found = ok(
        &mut bob,
        "search",
        json!({"query": "LARK-212", "scope": ["notes"], "author": {"agent": "alice-assistant"}}),
    );
    assert_eq!(found["hits"].as_array().unwrap().len(), 1);
    assert_eq!(found["hits"][0]["by"]["actor"], "agent:review-bot");
}

/// Eval question g080: review-bot read an org note and a note of team platform, then
/// wrote to the org note. Who reads the team's vault sees both notes the line rested
/// on; who does not sees the org one alone; and no file of the org vault names the
/// team's note. The same answers come from an index rebuilt from scratch.
#[test]
fn the_read_set_of_a_write_shows_each_reader_the_notes_it_may_read() {
    let o = org();
    let mut bot = Ctx::open_as(o.t.root.clone(), Some(caller("agent:review-bot")), true).unwrap();
    let checksum = ok(&mut bot, "read", json!({"note": "handbook.md"}))["loc"]["checksum"].clone();
    ok(
        &mut bot,
        "read",
        json!({"vault": "team/platform", "note": "teams/oncall.md"}),
    );
    ok(
        &mut bot,
        "note_append",
        json!({"vault": "org", "note": "handbook.md", "expected_checksum": checksum,
               "observations": [{"category": "fact", "text": "Ticket COBRA-7 was triaged", "provenance": "stated", "unsourced": "test"}]}),
    );
    drop(bot);

    let served = |chain: &str| -> Vec<(String, String)> {
        let mut ctx = session(&o.t, chain);
        let links = ok(
            &mut ctx,
            "links",
            json!({"vault": "org", "note": "handbook.md", "kind": ["evidence"], "direction": "out"}),
        );
        let mut out: Vec<(String, String)> = links["edges"]
            .as_array()
            .unwrap()
            .iter()
            .filter(|e| e["from"]["vault"] == "org" && e["from"]["note"] == "handbook.md")
            .map(|e| {
                (
                    e["to"]["vault"].as_str().unwrap().to_string(),
                    e["to"]["note"].as_str().unwrap().to_string(),
                )
            })
            .collect();
        out.sort();
        out.dedup();
        out
    };
    let both = [
        ("org".to_string(), "handbook.md".to_string()),
        ("team/platform".to_string(), "teams/oncall.md".to_string()),
    ];
    assert_eq!(served("person:alice"), both);
    assert_eq!(served("person:bob"), both[..1]);

    // Nothing under the org vault, its write log included, names the team's note.
    let mut pending = vec![o.t.root.dir().join("vaults/org")];
    while let Some(dir) = pending.pop() {
        for e in std::fs::read_dir(&dir).unwrap() {
            let path = e.unwrap().path();
            if path.is_dir() {
                pending.push(path);
            } else {
                let text = String::from_utf8_lossy(&std::fs::read(&path).unwrap()).into_owned();
                assert!(
                    !text.contains("oncall") && !text.contains("team/platform"),
                    "{}: {text}",
                    path.display()
                );
            }
        }
    }

    // The index is derived: deleted and rebuilt, it gives the same answers.
    let before = (served("person:alice"), served("person:bob"));
    std::fs::remove_dir_all(o.t.root.index_dir()).unwrap();
    let lease = o.t.lease();
    sync_vault(&o.t.root, &lease).unwrap();
    drop(lease);
    assert_eq!((served("person:alice"), served("person:bob")), before);
}

#[test]
fn status_reports_the_chain_and_the_vaults_it_reaches() {
    let o = org();
    let mut alice = session(&o.t, "person:alice > agent:alice-assistant");
    let status = ok(&mut alice, "status", json!({}));
    let server = &status["server"];
    assert_eq!(
        strings(&server["chain"]),
        ["person:alice", "agent:alice-assistant"]
    );
    assert_eq!(server["identity_trust"], "local");
    assert_eq!(strings(&server["vaults"]), ALICE_READS);
    assert_eq!(
        strings(&server["write_vaults"]),
        ["person/alice", "org", "team/platform"]
    );
    // The counts are of the vaults the caller reads only.
    let mut bob = session(&o.t, "person:bob");
    let status = ok(&mut bob, "status", json!({}));
    assert_eq!(status["vault"]["notes"], 2);
    assert_eq!(strings(&status["server"]["vaults"]), ["org", "person/bob"]);
}

#[test]
fn status_counts_rejected_author_records_of_the_vaults_the_caller_reads() {
    let o = org();
    // A record whose id does not match its fields (contract 5.1), in a team vault that
    // alice reads and bob does not.
    let dir =
        o.t.root
            .dir()
            .join("vaults/team/platform/.exograph/authors");
    std::fs::create_dir_all(&dir).unwrap();
    std::fs::write(
        dir.join("00000000.md"),
        "---\ntype: author\nid: 00000000\nkind: ai\nactor: agent:juno\nchain: agent:juno\nidentity_trust: local\ncreated: 2026-12-05\n---\n",
    )
    .unwrap();
    sync_vault(&o.t.root, &o.t.lease()).unwrap();
    let mut alice = session(&o.t, "person:alice");
    assert_eq!(
        ok(&mut alice, "status", json!({}))["vault"]["rejected_authors"],
        1
    );
    let mut bob = session(&o.t, "person:bob");
    assert_eq!(
        ok(&mut bob, "status", json!({}))["vault"]["rejected_authors"],
        0
    );
}

#[test]
fn a_session_without_a_caller_reads_nothing_on_a_schema_2_root() {
    let o = org();
    let mut nobody = Ctx::open_as(o.t.root.clone(), None, false).unwrap();
    let found = ok(
        &mut nobody,
        "search",
        json!({"query": "orgword", "scope": ["notes"]}),
    );
    assert_eq!(found["hits"], json!([]));
    assert_eq!(found["vaults"], json!([]));
    assert_eq!(
        err(&mut nobody, "read", json!({"note": "handbook.md"})).code(),
        "not_found"
    );
}

#[test]
fn notes_citing_code_are_those_of_the_vaults_given() {
    let o = org();
    let catalog = Catalog::open_ro(&o.t.root).unwrap();
    // No note here cites code; the filter must still hold on an empty answer and on
    // every vault.
    for vaults in [Vaults::All, Vaults::Only(Vec::new())] {
        assert!(
            vault::notes_citing_in(&catalog.conn, &vaults, "example.test/r", "", None)
                .unwrap()
                .is_empty()
        );
    }
}

#[test]
fn a_schema_2_root_announces_the_vault_arguments() {
    let v2 = exograph::mcp::tool_defs().unwrap();
    for (name, wanted) in [
        ("search", true),
        ("read", true),
        ("links", true),
        ("note_append", true),
        ("symbol", false),
        ("history", false),
        ("map", false),
        ("status", false),
    ] {
        let props = |defs: &[exograph::mcp::schema::ToolDef]| {
            defs.iter().find(|d| d.name == name).unwrap().input_schema["properties"]
                .get("vault")
                .is_some()
        };
        assert_eq!(props(&v2), wanted, "{name}");
    }
}

/// Finding A1: the ranking of a caller's note hits depends on the vaults it reads and
/// on nothing else. bob owns four notes that put a probe word and a second word in
/// different proportions; whether the second word also occurs in vaults he cannot read
/// (person/alice, team/platform) must not change his scores, order, `more`, or the
/// partial-match fallback, for the whole word or a prefix of it.
#[test]
fn note_ranking_ignores_the_words_of_vaults_out_of_reach() {
    let o = org();
    let notes = [
        ("pa.md", "probe probe probe probe zeusproject"),
        (
            "pb.md",
            "probe zeusproject zeusproject zeusproject zeusproject",
        ),
        ("ca.md", "probe probe probe probe qqcontrol"),
        ("cb.md", "probe qqcontrol qqcontrol qqcontrol qqcontrol"),
    ];
    for (path, line) in notes {
        let file = o.t.root.dir().join("vaults/person/bob").join(path);
        std::fs::write(&file, format!("# Note {path}\n\n- [fact] {line} #stated\n")).unwrap();
    }
    let answers = |t: &TestRoot| -> Vec<Value> {
        let mut bob = session(t, "person:bob");
        let mut out = Vec::new();
        for query in [
            json!({"query": "probe zeusproject", "scope": ["notes"]}),
            json!({"query": "probe qqcontrol", "scope": ["notes"]}),
            json!({"query": "probe zeus", "scope": ["notes"]}),
            json!({"query": "probe zeusproject", "scope": ["notes"], "limit": 1}),
            json!({"query": "probe zeusproject nothere", "scope": ["notes"]}),
            json!({"query": "zeusproject", "scope": ["notes"]}),
        ] {
            let found = ok(&mut bob, "search", query);
            out.push(
                json!({"hits": found["hits"], "more": found["more"], "match": found["match"]}),
            );
        }
        out
    };
    let lease = o.t.lease();
    sync_vault(&o.t.root, &lease).unwrap();
    drop(lease);
    let without = answers(&o.t);
    // The order inside bob's own vault is not a tie the test would pass on by chance.
    assert_ne!(without[0]["hits"][0], without[0]["hits"][1]);

    for (vault, path, text) in [
        (
            "person/alice",
            "z1.md",
            "Zeus one\n\n- [fact] zeusproject zeusproject #stated\n",
        ),
        (
            "person/alice",
            "z2.md",
            "Zeus two\n\n- [fact] the zeusproject budget #stated\n",
        ),
        (
            "team/platform",
            "z3.md",
            "Zeus three\n\n- [fact] zeusproject rollout #stated\n",
        ),
        (
            "team/platform",
            "z4.md",
            "Long\n\n- [fact] a much longer note about nothing in particular at all, padding padding padding padding #stated\n",
        ),
    ] {
        write(&o.t.root, vault, path, text);
    }
    let lease = o.t.lease();
    sync_vault(&o.t.root, &lease).unwrap();
    drop(lease);
    let with = answers(&o.t);
    assert_eq!(with, without);
}
