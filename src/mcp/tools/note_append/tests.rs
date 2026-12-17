//! `note_append` from inside the crate: the parts that need the session's private
//! doors. A fixed clock ([`run_at`], run behind the validation and recording step of
//! [`call_with`]), the number of a write ([`number_is_free`] and `ctx.writes`) and a
//! lease handed over ([`Ctx::adopt_lease`]).
//!
//! Everything a caller of the library can see is tested in `tests/tool_note_append.rs`,
//! the read-set a write logs among it: `the_log_holds_what_the_session_was_served`.

use std::path::Path;
use std::sync::Arc;

use serde_json::{Value, json};

use super::*;
use crate::git::testkit::TestRepo;
use crate::mcp::support::to_value;
use crate::mcp::types::Verbosity;
use crate::mcp::{call_tool, call_with};
use crate::store::testkit::{self, AGENT, TestRoot, wait_for_lease};
use crate::store::{SyncOptions, sync_all, sync_vault};
use crate::text::{Pattern, SearchMode};
use crate::util::{line_id, note_checksum, parse_rfc3339};
use crate::vault::NoteQuery;

const PAYMENTS: &str = "example.test/acme/payments";
const PRICE_RS: &str = "/// A client.\npub struct PricingClient {\n    base: u32,\n}\n\nimpl PricingClient {\n    /// The price.\n    pub fn price(&self) -> u32 {\n        self.round()\n    }\n\n    fn round(&self) -> u32 {\n        self.base\n    }\n}\n";
const SOURCE: &str = "sources/reviews/pricing-review-2026-11-28.md";
const SOURCE_TEXT: &str = "---\ntitle: Pricing review 2026-11-28\ntype: meeting\n---\n# Pricing review 2026-11-28\n\nm4 Alex: every price lookup goes through the pricing client.\n";
const PRICING: &str = "projects/pricing.md";
const PRICING_TEXT: &str = "---\ntitle: Pricing\ntype: project\n---\n# Pricing\n\n## Observations\n\n- [fact] Pricing is owned by the payments team #stated (by:alex 2026-11-01) (unsourced - owner fiat, planning 2026-11-01) (2026-11-01)\n";

fn words(query: &str) -> Pattern {
    Pattern {
        query: query.to_string(),
        mode: SearchMode::Words,
        case_sensitive: false,
    }
}

/// A root with one fetched and indexed repository and two notes, and the session that
/// holds its lease.
fn indexed(dir: &Path) -> (TestRepo, TestRoot, Ctx) {
    let mut repo = TestRepo::init(dir.join("upstream/payments"));
    repo.write("src/price.rs", PRICE_RS);
    repo.commit("Add the pricing client");
    let t = TestRoot::new(dir.join("root"), &[(PAYMENTS, &repo)]);
    t.write_note(SOURCE, SOURCE_TEXT);
    t.write_note(PRICING, PRICING_TEXT);
    let ctx = testkit::open(t.root.clone(), Some(AGENT.to_string()), true).unwrap();
    assert!(ctx.is_indexer(), "a fresh root's lease is free");
    let report = sync_all(&t.root, ctx.lease().unwrap(), &SyncOptions::default()).unwrap();
    assert!(report.ok(), "{report:?}");
    (repo, t, ctx)
}

/// Every entry of every write-log file of the vault `root` is narrowed to
/// ([`TestRoot::vault`]), in file and line order.
fn log_entries(root: &Root) -> Vec<Value> {
    let mut files = Vec::new();
    for month in std::fs::read_dir(root.writes_dir()).unwrap() {
        for file in std::fs::read_dir(month.unwrap().path()).unwrap() {
            files.push(file.unwrap().path());
        }
    }
    files.sort();
    files
        .iter()
        .flat_map(|path| {
            std::fs::read_to_string(path)
                .unwrap()
                .lines()
                .map(|line| serde_json::from_str(line).unwrap())
                .collect::<Vec<Value>>()
        })
        .collect()
}

fn fact(text: &str) -> Value {
    json!({ "category": "fact", "text": text, "provenance": "stated",
            "sources": [{ "title": "Pricing review 2026-11-28", "at": "m4" }] })
}

/// The contract's own example (sections 4.2, 4.4, 5.1 and 5.2) through the tool, with
/// the clock, the session and the client fixed. Since version 2 the author is a version
/// 2 record (section 7.5): the chain `person:alex > agent:claude-code`, so its id, and
/// with it the stamp and the line id, are no longer the ones section 4 prints; the note's
/// head and the log entry are, with the log's new `vault`.
#[test]
fn the_contracts_example_comes_out_of_the_tool() {
    let tmp = tempfile::tempdir().unwrap();
    let t = TestRoot::with_config(
        tmp.path().join("root"),
        "schema = 2\norganisation = \"alex\"\n\n[[repo]]\nurl = \"https://github.com/acme/payments.git\"\n\n[people.alex]\n\n[agents.claude-code]\nowner = \"person:alex\"\n",
    )
    .in_vault("person/alex");
    t.write_note(SOURCE, SOURCE_TEXT);
    let mut ctx = testkit::open(t.root.clone(), Some("claude-code".into()), false).unwrap();
    ctx.session = "8c41d2e09a7b".into();
    ctx.session_started = parse_rfc3339("2026-11-30T21:00:00Z").unwrap();
    ctx.set_client(&rmcp::model::Implementation::new("claude-code", "2.1.332"));
    ctx.writes = 2;
    let now = parse_rfc3339("2026-11-30T22:14:05Z").unwrap();
    let today = NoteDate::parse("2026-11-30").unwrap();
    let anchor = "code://github.com/acme/payments/src/price.rs#PricingClient.price@4f2a9c0d1e5b7a8c9d0e1f2a3b4c5d6e7f8a9b0c";

    let args = json!({
        "note": "projects/pricing.md",
        "title": "Pricing",
        "type": "project",
        "model": "anthropic/claude-fable-5-2",
        "observations": [
            { "category": "decision", "text": format!("Price lookups go through {anchor}"),
              "provenance": "inferred", "date": "2026-11-28",
              "sources": [{ "title": "Pricing review 2026-11-28", "at": "m4" }] },
            { "category": "status", "text": "Quotes were served from the legacy cache",
              "provenance": "stated", "date": "2026-07-27",
              "effective_from": "2026-06-10", "effective_to": "2026-07-27",
              "sources": [{ "title": "Pricing review 2026-11-28", "at": "m9" }] }
        ],
        "relations": [{ "type": "depends_on", "target": "Claims Intake" }],
        "verbosity": "detailed"
    });
    let result = call_with(&mut ctx, "note_append", &args, |ctx, call| {
        assert_eq!(call.verbosity, Verbosity::Detailed);
        to_value(&run_at(ctx, call, now, today)?)
    })
    .unwrap();

    let decision = format!(
        "- [decision] Price lookups go through {anchor} #inferred (by:claude-code@5d4553b9 2026-11-30) src:[[Pricing review 2026-11-28]] @m4 (2026-11-28)"
    );
    let status = "- [status] @effective[2026-06-10,2026-07-27) Quotes were served from the legacy cache #stated (by:claude-code@5d4553b9 2026-11-30) src:[[Pricing review 2026-11-28]] @m9 (2026-07-27)";
    let relation = "- depends_on [[Claims Intake]]";
    let note = format!(
        "---\ntitle: Pricing\ntype: project\nderived: true\nauthor: claude-code\ncreated: 2026-11-30\n---\n# Pricing\n\n## Observations\n\n{decision}\n{status}\n\n## Relations\n\n{relation}\n"
    );
    let vault = t.vault();
    let on_disk = std::fs::read_to_string(vault.vault_dir().join("projects/pricing.md")).unwrap();
    assert_eq!(on_disk, note);

    assert_eq!(
        result,
        json!({
            "vault": "person/alex",
            "note": "projects/pricing.md",
            "checksum": note_checksum(note.as_bytes()),
            "write_id": "8c41d2e09a7b.3",
            "author": {
                "id": "5d4553b9", "kind": "ai", "actor": "agent:claude-code",
                "chain": ["person:alex", "agent:claude-code"],
                "owners": { "agent:claude-code": "person:alex" }, "identity_trust": "local",
                "model": "anthropic/claude-fable-5-2", "model_trust": "client-reported",
                "harness": "claude-code 2.1.332", "harness_trust": "client-reported",
                "origin": "record"
            },
            "written": [
                { "line": 12, "line_id": line_id(&decision) },
                { "line": 13, "line_id": line_id(status) },
                { "line": 17, "line_id": line_id(relation) }
            ],
            "text": [decision, status, relation],
            "served": { "code": [], "commits": [], "notes": [], "tools": {} }
        })
    );
    assert_eq!(ctx.writes, 3);

    let record = std::fs::read_to_string(vault.authors_dir().join("5d4553b9.md")).unwrap();
    assert_eq!(
        record,
        "---\ntype: author\nid: 5d4553b9\nkind: ai\nactor: agent:claude-code\nchain: person:alex > agent:claude-code\nowners: agent:claude-code=person:alex\nidentity_trust: local\nmodel: anthropic/claude-fable-5-2\nmodel_trust: client-reported\nharness: claude-code 2.1.332\nharness_trust: client-reported\ncreated: 2026-11-30\n---\n"
    );

    let log = std::fs::read_to_string(
        vault
            .writes_dir()
            .join("2026-11")
            .join("8c41d2e09a7b.jsonl"),
    )
    .unwrap();
    assert_eq!(log.lines().count(), 1);
    let entry: Value = serde_json::from_str(log.trim_end()).unwrap();
    assert_eq!(
        entry,
        json!({
            "v": 1,
            "id": "8c41d2e09a7b.3",
            // The first write to the vault (contract 5.2).
            "order": 1,
            "time": "2026-11-30T22:14:05Z",
            "session": "8c41d2e09a7b",
            "author": "5d4553b9",
            "vault": "person/alex",
            "note": "projects/pricing.md",
            "before": null,
            "after": note_checksum(note.as_bytes()),
            "lines": [decision, status, relation],
            "served": { "code": [], "commits": [], "notes": [], "tools": {} }
        })
    );
}

#[test]
fn a_number_is_free_until_the_log_holds_it() {
    let tmp = tempfile::tempdir().unwrap();
    let t = TestRoot::new(tmp.path().join("root"), &[]);
    // The log of the vault a write lands in. The number is looked up in every vault's.
    let writes = t.vault().writes_dir();
    let session = "5e5510000001";
    assert!(
        number_is_free(&t.root, session, 1),
        "no log directory at all"
    );

    let month = writes.join("2026-11");
    std::fs::create_dir_all(&month).unwrap();
    // Something that is not a month directory does not get in the way.
    std::fs::write(writes.join("README"), "not a directory\n").unwrap();
    assert!(
        number_is_free(&t.root, session, 1),
        "no file of the session"
    );

    std::fs::write(
        month.join(format!("{session}.jsonl")),
        format!(
            "{{\"v\":1,\"id\":\"{session}.1\"}}\nnot json\n{{\"v\":1,\"id\":\"{session}.3\"}}\n"
        ),
    )
    .unwrap();
    assert!(!number_is_free(&t.root, session, 1));
    assert!(number_is_free(&t.root, session, 2));
    assert!(!number_is_free(&t.root, session, 3));
    assert!(
        number_is_free(&t.root, "5e5510000002", 1),
        "another session's numbers are its own"
    );
    // The same session in another month's directory counts too.
    let other = writes.join("2026-12");
    std::fs::create_dir_all(&other).unwrap();
    std::fs::write(
        other.join(format!("{session}.jsonl")),
        format!("{{\"v\":1,\"id\":\"{session}.2\"}}\n"),
    )
    .unwrap();
    assert!(!number_is_free(&t.root, session, 2));
}

/// A write whose log line was written and whose note could not be put in place is an
/// abandoned write. Its number is spent: the next write gets the next one, and the
/// index credits the lines to the write that landed.
#[cfg(unix)]
#[test]
fn an_abandoned_write_spends_its_number() {
    use std::os::unix::fs::PermissionsExt;

    let tmp = tempfile::tempdir().unwrap();
    let (_repo, t, mut ctx) = indexed(tmp.path());
    let dir = t.vault().vault_dir().join("projects");
    let sum = note_checksum(PRICING_TEXT.as_bytes());
    let args = json!({
        "note": PRICING,
        "expected_checksum": sum,
        "observations": [fact("Every price lookup goes through the pricing client")]
    });

    // A failure before anything is written spends nothing.
    let stale = call_tool(
        &mut ctx,
        "note_append",
        &json!({"note": PRICING, "expected_checksum": format!("sha256:{}", "0".repeat(64)),
                "observations": [fact("x")]}),
    )
    .unwrap_err();
    assert_eq!(stale.code(), "stale_checksum");
    assert_eq!(ctx.writes, 0);

    // The directory of the note cannot be written to: the temporary file fails, after
    // the log line.
    std::fs::set_permissions(&dir, std::fs::Permissions::from_mode(0o555)).unwrap();
    let outcome = call_tool(&mut ctx, "note_append", &args);
    std::fs::set_permissions(&dir, std::fs::Permissions::from_mode(0o755)).unwrap();
    let Err(error) = outcome else {
        // Running as a user that file permissions do not hold back: nothing to see.
        return;
    };
    assert_eq!(error.code(), "internal", "{error}");
    assert_eq!(
        std::fs::read_to_string(dir.join("pricing.md")).unwrap(),
        PRICING_TEXT,
        "the note is as it was"
    );
    let entries = log_entries(&t.vault());
    assert_eq!(entries.len(), 1, "the log line was written first");
    assert_eq!(entries[0]["id"], format!("{}.1", ctx.session));
    assert_eq!(ctx.writes, 1, "the number is spent");
    assert!(
        !ctx.read_set.tools.contains_key("note_append"),
        "a failed call is not counted"
    );

    // The same call again lands as write 2.
    let result = call_tool(&mut ctx, "note_append", &args).unwrap();
    let second = format!("{}.2", ctx.session);
    assert_eq!(result["write_id"], second.as_str());
    assert_eq!(ctx.writes, 2);
    let ids: Vec<Value> = log_entries(&t.vault())
        .iter()
        .map(|e| e["id"].clone())
        .collect();
    assert_eq!(ids.len(), 2);
    assert_ne!(ids[0], ids[1], "no id twice in the log");

    // Both entries name the same line. The index keeps a write for each and credits the
    // line to one of them, never to an id that is in the log twice.
    let catalog = ctx.views.catalog(&ctx.root).unwrap();
    let read = vault::read(catalog, &ctx.root, PRICING, None, 400, true).unwrap();
    let line = result["written"][0]["line"].as_u64().unwrap() as u32;
    let written = read
        .lines
        .unwrap()
        .into_iter()
        .find(|l| l.loc.lines == Some([line, line]))
        .expect("the new line is an observation line");
    let credited = written.write_id.expect("the line came from a write");
    assert!(
        ids.contains(&json!(credited)),
        "{credited} is one of {ids:?}"
    );
}

/// A reader does not index. Once it is handed the lease it does, in the same call that
/// writes. The search is by word, which is answered from the catalog's word index; a
/// literal search reads the files and would find the line either way.
#[test]
fn a_reader_that_takes_the_lease_over_indexes_its_own_writes() {
    let tmp = tempfile::tempdir().unwrap();
    let (_repo, t, holder) = indexed(tmp.path());
    let mut reader = testkit::open(t.root.clone(), Some(AGENT.to_string()), true).unwrap();
    assert!(!reader.is_indexer());
    let find = |ctx: &mut Ctx, word: &str| -> usize {
        let catalog = ctx.views.catalog(&ctx.root).unwrap();
        vault::search(
            catalog,
            &ctx.root,
            &NoteQuery {
                pattern: words(word),
                ..NoteQuery::default()
            },
        )
        .unwrap()
        .len()
    };

    let first = call_tool(
        &mut reader,
        "note_append",
        &json!({"note": PRICING, "expected_checksum": note_checksum(PRICING_TEXT.as_bytes()),
                "observations": [fact("Written by a reader before the zebrafinch handover")]}),
    )
    .unwrap();
    assert_eq!(find(&mut reader, "zebrafinch"), 0);

    // The holder goes away; the reader's indexer thread would now take the lease.
    drop(holder);
    reader.adopt_lease(Arc::new(wait_for_lease(&t.root)));
    assert!(reader.is_indexer());
    call_tool(
        &mut reader,
        "note_append",
        &json!({"note": PRICING, "expected_checksum": first["checksum"],
                "observations": [fact("Written by the same session after the quetzal handover")]}),
    )
    .unwrap();
    assert_eq!(find(&mut reader, "quetzal"), 1);
    assert_eq!(
        find(&mut reader, "zebrafinch"),
        1,
        "the pass indexes the whole vault, the earlier write included"
    );
    // Nothing more to do for the pass the server's indexer would run next.
    let stats = sync_vault(&t.root, reader.lease().unwrap()).unwrap();
    assert_eq!(stats.lines, 3);
}
