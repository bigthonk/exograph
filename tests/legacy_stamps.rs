//! Lines whose stamps carry no author id, on a schema-2 root (contract 5.1 and 7.5).
//!
//! Notes written before stamps carried ids say `(by:<name> <date>)`, or nothing at all.
//! Such a line has an implicit author: the kind `[legacy]` gives the name, else the kind
//! of its `[agents]` table, else `unknown`; a name under `[people]` is that person, any
//! other is `agent:<name>`; no owner, model or harness; and the version 1 id of the name
//! under the organisation. A stamp that carries an id names an author record, and a
//! record is read whichever version wrote it.
//!
//! Every answer here is pinned to its literal value, ids included: these are the answers
//! an existing vault gets today, and no change to the binary may move them.

use std::collections::BTreeSet;

use exograph::access::{Caller, Chain};
use exograph::mcp::types::AuthorKind;
use exograph::mcp::{Ctx, call_tool};
use exograph::store::testkit::TestRoot;
use exograph::store::{Config, sync_vault};
use serde_json::{Value, json};

/// Two people, an agent owned by one of them, and a `[legacy]` table that holds every
/// kind: a name that is nothing else (`claude`, `echo`, `gpt`) and a name that is also
/// a person (`alex`).
const CONFIG: &str = r#"schema       = 2
organisation = "larkspur"

[people.alex]

[people.alice]
teams = ["platform"]

[agents.claude-code]
kind  = "ai"
owner = "person:alex"

[legacy]
claude = "ai"
alex   = "human"
echo = "mixed"
gpt    = "unknown"
"#;

/// The org vault's note. Its frontmatter names an author, for the line without a stamp.
const LOG: &str = "---
title: November log
type: note
author: claude
---
# November log

- [fact] legacy-ai: a name under legacy as ai #stated (by:claude 2026-11-02) (2026-11-02)
- [fact] legacy-human: a name under people and legacy #stated (by:alex 2026-11-01) (2026-11-01)
- [decision] legacy-mixed: a name under legacy as mixed #stated (by:echo 2026-11-03) (2026-11-03)
- [fact] legacy-unknown: a name under legacy as unknown #stated (by:gpt 2026-11-03) (2026-11-03)
- [fact] no-table: a name the config lacks #stated (by:stranger 2026-11-04) (2026-11-04)
- [fact] listed-agent: the name of a listed agent #stated (by:claude-code 2026-11-30) (2026-11-30)
- [fact] person-only: a person outside legacy #stated (by:alice 2026-11-09) (2026-11-09)
- [fact] id-without-record: an id no record has #stated (by:claude@00000000 2026-11-05) (2026-11-05)
- [fact] v1-record: an id of a version 1 record #stated (by:claude-code@015ee0e9 2026-11-30) (2026-11-30)
- [fact] v2-record: an id of a version 2 record #stated (by:claude-code@5d4553b9 2026-09-15) (2026-09-15)
- [fact] no-stamp: the frontmatter author #stated (2026-11-06)
";

/// A note in alex's own vault, with no frontmatter author.
const PRICING: &str = "---
title: Pricing
type: note
---
# Pricing

- [fact] private-legacy: a private line by a legacy name #stated (by:claude 2026-11-07) (2026-11-07)
- [fact] nobody: no stamp and no frontmatter author #stated (2026-11-08)
";

/// The author record of contract 5.1, as a binary wrote it between 2026-11-30 and
/// 2026-12-03: version 1 fields (`principal` and `agent`).
const RECORD_V1: &str = "---
type: author
id: 015ee0e9
kind: ai
principal: alex
agent: claude-code
model: anthropic/claude-fable-5-2
model_trust: client-reported
harness: claude-code 2.1.332
harness_trust: client-reported
created: 2026-11-30
---
";

/// A version 2 record of the same agent acting for alex (`fixtures/vault` holds it too).
const RECORD_V2: &str = "---
type: author
id: 5d4553b9
kind: ai
actor: agent:claude-code
chain: person:alex > agent:claude-code
owners: agent:claude-code=person:alex
identity_trust: local
model: anthropic/claude-fable-5-2
model_trust: client-reported
harness: claude-code 2.1.332
harness_trust: client-reported
created: 2026-09-15
---
";

/// Text every observation line of both notes holds, for a search that is narrowed by
/// its author filter alone.
const EVERY_LINE: &str = "#stated";

struct Fixture {
    _tmp: tempfile::TempDir,
    t: TestRoot,
}

fn write(t: &TestRoot, vault: &str, path: &str, text: &str) {
    let file = t.root.dir().join("vaults").join(vault).join(path);
    std::fs::create_dir_all(file.parent().unwrap()).unwrap();
    std::fs::write(file, text).unwrap();
}

fn sync(t: &TestRoot) {
    let lease = t.lease();
    sync_vault(&t.root, &lease).unwrap();
}

fn fixture() -> Fixture {
    let tmp = tempfile::tempdir().unwrap();
    let t = TestRoot::with_config(tmp.path().join("root"), CONFIG);
    write(&t, "org", "log/2026-11.md", LOG);
    write(&t, "org", ".exograph/authors/015ee0e9.md", RECORD_V1);
    write(&t, "org", ".exograph/authors/5d4553b9.md", RECORD_V2);
    write(&t, "person/alex", "projects/pricing.md", PRICING);
    sync(&t);
    Fixture { _tmp: tmp, t }
}

fn session(t: &TestRoot, chain: &str) -> Ctx {
    let caller = Caller::local(Chain::parse(chain).unwrap());
    Ctx::open_as(t.root.clone(), Some(caller), false).unwrap()
}

fn ok(ctx: &mut Ctx, tool: &str, args: Value) -> Value {
    call_tool(ctx, tool, &args).unwrap_or_else(|e| panic!("{tool} {args}: {e}"))
}

/// The author of the line of `note` whose text starts with `marker`, as `read` at
/// detailed verbosity gives it.
fn author_of(read: &Value, marker: &str) -> Value {
    let text: Vec<&str> = read["text"].as_str().unwrap().lines().collect();
    let found: Vec<&Value> = read["lines"]
        .as_array()
        .unwrap()
        .iter()
        .filter(|line| {
            let first = line["loc"]["lines"][0].as_u64().unwrap() as usize;
            text[first - 1].contains(&format!("] {marker}: "))
        })
        .collect();
    assert_eq!(found.len(), 1, "one line is marked {marker}");
    found[0]["author"].clone()
}

/// An implicit author: no owner, no model, no harness, local trust.
fn implicit(actor: &str, kind: &str, id: &str) -> Value {
    json!({
        "actor": actor,
        "chain": [actor],
        "id": id,
        "identity_trust": "local",
        "kind": kind,
        "origin": "implicit",
        "owners": {},
    })
}

/// The org note and the private note, read by `chain` at detailed verbosity.
fn read_both(t: &TestRoot, chain: &str) -> (Value, Value) {
    let mut ctx = session(t, chain);
    let log = ok(
        &mut ctx,
        "read",
        json!({"note": "log/2026-11.md", "vault": "org", "verbosity": "detailed"}),
    );
    let pricing = ok(
        &mut ctx,
        "read",
        json!({"note": "projects/pricing.md", "vault": "person/alex", "verbosity": "detailed"}),
    );
    (log, pricing)
}

/// The markers of the note lines a search with `author` finds, over both notes.
fn found_by(ctx: &mut Ctx, author: Value) -> BTreeSet<String> {
    let found = ok(
        ctx,
        "search",
        json!({"query": EVERY_LINE, "mode": "literal", "scope": ["notes"], "author": author, "limit": 200}),
    );
    assert_eq!(found["more"], false);
    markers(ctx, &found)
}

/// The marker (the word before the first colon of its text) of every note hit.
fn markers(ctx: &mut Ctx, found: &Value) -> BTreeSet<String> {
    found["hits"]
        .as_array()
        .unwrap()
        .iter()
        .map(|hit| {
            let loc = &hit["loc"];
            let note = ok(
                ctx,
                "read",
                json!({"note": loc["note"], "vault": loc["vault"]}),
            );
            let line = loc["lines"][0].as_u64().unwrap() as usize;
            let text = note["text"]
                .as_str()
                .unwrap()
                .lines()
                .nth(line - 1)
                .unwrap();
            let (_, rest) = text.split_once("] ").unwrap();
            rest.split_once(':').unwrap().0.to_string()
        })
        .collect()
}

fn set(markers: &[&str]) -> BTreeSet<String> {
    markers.iter().map(|m| m.to_string()).collect()
}

/// `[legacy]` is a table of schema 2 as it was of schema 1: it takes the four kinds,
/// `mixed` and `unknown` included, and refuses anything else.
#[test]
fn a_schema_2_config_reads_its_legacy_table() {
    let config = Config::parse(CONFIG).unwrap();
    assert_eq!(
        config
            .legacy
            .iter()
            .map(|(name, kind)| (name.as_str(), *kind))
            .collect::<Vec<_>>(),
        [
            ("alex", AuthorKind::Human),
            ("claude", AuthorKind::Ai),
            ("echo", AuthorKind::Mixed),
            ("gpt", AuthorKind::Unknown),
        ]
    );
    let e = Config::parse(&format!("{CONFIG}old = \"robot\"\n")).unwrap_err();
    assert_eq!(
        e.to_string(),
        "config: [legacy] old: kind must be human, ai, mixed or unknown, not \"robot\""
    );
}

#[test]
fn a_stamp_without_an_id_reads_as_the_implicit_author_of_its_name() {
    let f = fixture();
    let (log, pricing) = read_both(&f.t, "person:alex");

    // The kind comes from [legacy]; the name is no person, so it is an agent.
    assert_eq!(
        author_of(&log, "legacy-ai"),
        implicit("agent:claude", "ai", "5b905540")
    );
    assert_eq!(
        author_of(&log, "legacy-mixed"),
        implicit("agent:echo", "mixed", "626521b4")
    );
    assert_eq!(
        author_of(&log, "legacy-unknown"),
        implicit("agent:gpt", "unknown", "db887625")
    );
    // A name under [people] is that person, with the kind [legacy] gives it.
    assert_eq!(
        author_of(&log, "legacy-human"),
        implicit("person:alex", "human", "eb9a52c3")
    );
    // A person [legacy] does not name has no kind.
    assert_eq!(
        author_of(&log, "person-only"),
        implicit("person:alice", "unknown", "037bd9fa")
    );
    // A listed agent has the kind of its table, and no owner: the line records none.
    assert_eq!(
        author_of(&log, "listed-agent"),
        implicit("agent:claude-code", "ai", "677741e5")
    );
    // A name in no table at all.
    assert_eq!(
        author_of(&log, "no-table"),
        implicit("agent:stranger", "unknown", "0e45f3ec")
    );
    // The same name has the same author in another vault.
    assert_eq!(
        author_of(&pricing, "private-legacy"),
        implicit("agent:claude", "ai", "5b905540")
    );
    assert_eq!(log["loc"]["vault"], "org");
    assert_eq!(pricing["loc"]["vault"], "person/alex");
}

#[test]
fn a_line_without_a_stamp_has_the_notes_author_or_none() {
    let f = fixture();
    let (log, pricing) = read_both(&f.t, "person:alex");
    assert_eq!(
        author_of(&log, "no-stamp"),
        implicit("agent:claude", "ai", "5b905540"),
        "the frontmatter author, as a stamp without an id would name it"
    );
    assert_eq!(
        author_of(&pricing, "nobody"),
        implicit("agent:unknown", "unknown", "840276a0"),
        "no stamp and no frontmatter author"
    );
}

#[test]
fn a_stamp_with_an_id_reads_its_record_of_either_version() {
    let f = fixture();
    let (log, _) = read_both(&f.t, "person:alex");

    // A version 1 record names a principal and an agent: the agent is the actor, and
    // the record's own principal answers for it.
    assert_eq!(
        author_of(&log, "v1-record"),
        json!({
            "actor": "agent:claude-code",
            "chain": ["agent:claude-code"],
            "harness": "claude-code 2.1.332",
            "harness_trust": "client-reported",
            "id": "015ee0e9",
            "identity_trust": "local",
            "kind": "ai",
            "model": "anthropic/claude-fable-5-2",
            "model_trust": "client-reported",
            "origin": "record",
            "owners": {"agent:claude-code": "person:alex"},
        })
    );
    assert_eq!(
        author_of(&log, "v2-record"),
        json!({
            "actor": "agent:claude-code",
            "chain": ["person:alex", "agent:claude-code"],
            "harness": "claude-code 2.1.332",
            "harness_trust": "client-reported",
            "id": "5d4553b9",
            "identity_trust": "local",
            "kind": "ai",
            "model": "anthropic/claude-fable-5-2",
            "model_trust": "client-reported",
            "origin": "record",
            "owners": {"agent:claude-code": "person:alex"},
        })
    );
    // An id that no record has: the implicit author of the stamp's name.
    assert_eq!(
        author_of(&log, "id-without-record"),
        implicit("agent:claude", "ai", "5b905540")
    );

    let mut ctx = session(&f.t, "person:alex");
    let status = ok(&mut ctx, "status", json!({}));
    assert_eq!(
        status["vault"]["rejected_authors"], 0,
        "both records are valid"
    );
}

#[test]
fn a_search_by_author_finds_lines_whose_stamps_carry_no_id() {
    let f = fixture();
    let mut ctx = session(&f.t, "person:alex");

    assert_eq!(
        found_by(&mut ctx, json!({"kind": "ai"})),
        set(&[
            "legacy-ai",
            "listed-agent",
            "id-without-record",
            "v1-record",
            "v2-record",
            "no-stamp",
            "private-legacy",
        ])
    );
    assert_eq!(
        found_by(&mut ctx, json!({"kind": "human"})),
        set(&["legacy-human"])
    );
    assert_eq!(
        found_by(&mut ctx, json!({"kind": "mixed"})),
        set(&["legacy-mixed"])
    );
    assert_eq!(
        found_by(&mut ctx, json!({"kind": "unknown"})),
        set(&["legacy-unknown", "no-table", "person-only", "nobody"])
    );
    // By the id of an implicit author, of a version 1 record and of a version 2 one.
    assert_eq!(
        found_by(&mut ctx, json!({"id": "5b905540"})),
        set(&[
            "legacy-ai",
            "id-without-record",
            "no-stamp",
            "private-legacy"
        ])
    );
    assert_eq!(
        found_by(&mut ctx, json!({"id": "626521b4"})),
        set(&["legacy-mixed"])
    );
    assert_eq!(
        found_by(&mut ctx, json!({"id": "015ee0e9"})),
        set(&["v1-record"])
    );
    assert_eq!(
        found_by(&mut ctx, json!({"id": "5d4553b9"})),
        set(&["v2-record"])
    );
    // By name: the agent anywhere in the chain.
    assert_eq!(
        found_by(&mut ctx, json!({"agent": "claude"})),
        set(&[
            "legacy-ai",
            "id-without-record",
            "no-stamp",
            "private-legacy"
        ])
    );
    assert_eq!(
        found_by(&mut ctx, json!({"agent": "claude-code"})),
        set(&["listed-agent", "v1-record", "v2-record"])
    );
    assert_eq!(
        found_by(&mut ctx, json!({"agent": "echo", "kind": "mixed"})),
        set(&["legacy-mixed"])
    );

    // A hit says who wrote the line, in short.
    let found = ok(
        &mut ctx,
        "search",
        json!({"query": "legacy-mixed", "scope": ["notes"], "verbosity": "detailed"}),
    );
    let hits = found["hits"].as_array().unwrap();
    assert_eq!(hits.len(), 1);
    assert_eq!(hits[0]["by"]["actor"], "agent:echo");
    assert_eq!(hits[0]["by"]["kind"], "mixed");

    // Counted by author, each implicit author is its own group.
    let groups = ok(
        &mut ctx,
        "search",
        json!({"query": EVERY_LINE, "mode": "literal", "scope": ["notes"], "group_by": "author"}),
    );
    let counts: Vec<(String, u64)> = groups["groups"]
        .as_array()
        .unwrap()
        .iter()
        .map(|g| {
            (
                g["key"].as_str().unwrap().to_string(),
                g["count"].as_u64().unwrap(),
            )
        })
        .collect();
    let count_of = |id: &str| {
        counts
            .iter()
            .find(|(key, _)| key.contains(id))
            .unwrap_or_else(|| panic!("no group for {id} in {counts:?}"))
            .1
    };
    assert_eq!(count_of("5b905540"), 4);
    assert_eq!(count_of("eb9a52c3"), 1);
    assert_eq!(count_of("626521b4"), 1);
    assert_eq!(count_of("0e45f3ec"), 1);
    assert_eq!(count_of("015ee0e9"), 1);
}

/// Who asks does not change who wrote a line: an agent acting for alex reads the same
/// authors, and a person who cannot read alex's vault still reads the org's.
#[test]
fn the_author_of_a_line_does_not_depend_on_the_caller() {
    let f = fixture();
    let as_alex = read_both(&f.t, "person:alex");
    let as_agent = read_both(&f.t, "person:alex > agent:claude-code");
    assert_eq!(as_alex.0["lines"], as_agent.0["lines"]);
    assert_eq!(as_alex.1["lines"], as_agent.1["lines"]);

    let mut alice = session(&f.t, "person:alice");
    let log = ok(
        &mut alice,
        "read",
        json!({"note": "log/2026-11.md", "vault": "org", "verbosity": "detailed"}),
    );
    assert_eq!(log["lines"], as_alex.0["lines"]);
    assert_eq!(log["lines"].as_array().unwrap().len(), 11);
    assert_eq!(
        found_by(&mut alice, json!({"id": "5b905540"})),
        set(&["legacy-ai", "id-without-record", "no-stamp"]),
        "the private line is out of alice's reach"
    );
}

/// The index is derived: deleted and rebuilt from the vaults and the config, it gives
/// every line the same author again (contract section 2).
#[test]
fn a_rebuilt_index_gives_every_line_the_same_author() {
    let f = fixture();
    let answers = |t: &TestRoot| {
        let (log, pricing) = read_both(t, "person:alex");
        let mut ctx = session(t, "person:alex");
        let by_kind: Vec<BTreeSet<String>> = ["ai", "human", "mixed", "unknown"]
            .iter()
            .map(|kind| found_by(&mut ctx, json!({"kind": kind})))
            .collect();
        let by_record = found_by(&mut ctx, json!({"id": "015ee0e9"}));
        let status = ok(&mut ctx, "status", json!({}));
        (log, pricing, by_kind, by_record, status["vault"].clone())
    };
    let before = answers(&f.t);
    assert_eq!(before.0["lines"].as_array().unwrap().len(), 11);
    assert_eq!(before.1["lines"].as_array().unwrap().len(), 2);
    assert_eq!(
        before.2.iter().map(BTreeSet::len).collect::<Vec<_>>(),
        [7, 1, 1, 4]
    );
    assert_eq!(before.3, set(&["v1-record"]));
    assert_eq!(before.4["rejected_authors"], 0);

    std::fs::remove_dir_all(f.t.root.index_dir()).unwrap();
    sync(&f.t);
    assert_eq!(answers(&f.t), before);
}

/// An author record of kind `mixed`, as a schema-1 binary wrote one for an agent whose
/// table said `kind = "mixed"`. A vault carried into a schema-2 root still holds such
/// records: each is read as it is, in either version (contract 7.5), though no agent of
/// schema 2 is `mixed` and nothing writes such a record now.
#[test]
fn a_record_of_kind_mixed_is_read_in_either_version() {
    let tmp = tempfile::tempdir().unwrap();
    let t = TestRoot::with_config(tmp.path().join("root"), CONFIG);
    write(
        &t,
        "org",
        ".exograph/authors/912f37f4.md",
        "---\ntype: author\nid: 912f37f4\nkind: mixed\nprincipal: alex\nagent: pair\ncreated: 2026-11-30\n---\n",
    );
    write(
        &t,
        "org",
        ".exograph/authors/50f1b5a9.md",
        "---\ntype: author\nid: 50f1b5a9\nkind: mixed\nactor: agent:pinned\nchain: person:alex > agent:pinned\nowners: agent:pinned=person:alex\nidentity_trust: local\nmodel: example/pinned-1\nmodel_trust: configured\nharness: house\nharness_trust: configured\ncreated: 2026-11-30\n---\n",
    );
    write(
        &t,
        "org",
        "log/mixed.md",
        "# Mixed\n\n- [fact] v1-mixed: a version 1 record of kind mixed #stated (by:pair@912f37f4 2026-11-30) (2026-11-30)\n- [fact] v2-mixed: a version 2 record of kind mixed #stated (by:pinned@50f1b5a9 2026-11-30) (2026-11-30)\n",
    );
    sync(&t);
    let mut ctx = session(&t, "person:alex");
    let read = ok(
        &mut ctx,
        "read",
        json!({"note": "log/mixed.md", "vault": "org", "verbosity": "detailed"}),
    );
    assert_eq!(
        author_of(&read, "v1-mixed"),
        json!({
            "actor": "agent:pair",
            "chain": ["agent:pair"],
            "id": "912f37f4",
            "identity_trust": "local",
            "kind": "mixed",
            "origin": "record",
            "owners": {"agent:pair": "person:alex"},
        })
    );
    assert_eq!(
        author_of(&read, "v2-mixed"),
        json!({
            "actor": "agent:pinned",
            "chain": ["person:alex", "agent:pinned"],
            "harness": "house",
            "harness_trust": "configured",
            "id": "50f1b5a9",
            "identity_trust": "local",
            "kind": "mixed",
            "model": "example/pinned-1",
            "model_trust": "configured",
            "origin": "record",
            "owners": {"agent:pinned": "person:alex"},
        })
    );
    let status = ok(&mut ctx, "status", json!({}));
    assert_eq!(status["vault"]["rejected_authors"], 0, "both are valid");
    assert_eq!(
        found_by(&mut ctx, json!({"kind": "mixed"})),
        set(&["v1-mixed", "v2-mixed"])
    );
}
