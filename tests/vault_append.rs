//! `note_append` from the outside: what lands in the vault, what is refused, and what
//! happens when several writers want the same note.

mod vault_fixture;

use std::collections::BTreeMap;
use std::path::Path;

use exograph::Error;
use exograph::access::{Caller, Chain, IdentityTrust, caller_from_flags};
use exograph::mcp::types::{AppendResult, AuthorKind, AuthorOrigin, Loc, NoteRead, ReadSet, Trust};
use exograph::store::testkit::{AGENT, TestRoot};
use exograph::store::{Catalog, Root, sync_vault};
use exograph::text::{Pattern, SearchMode};
use exograph::util::{line_id, note_checksum};
use exograph::vault::{self, AppendRequest, NoteQuery, Writer};
use serde_json::{Value, json};
use vault_fixture::{date, files_under, time};

const SESSION: &str = "5e5510000001";
const COMMIT: &str = "4f2a9c0d1e5b7a8c9d0e1f2a3b4c5d6e7f8a9b0c";

const SOURCE: &str = "sources/reviews/pricing-review-2026-11-28.md";
const SOURCE_TEXT: &str = "---\ntitle: Pricing review 2026-11-28\ntype: meeting\n---\n# Pricing review 2026-11-28\n\nm4 Alex: every price lookup goes through the pricing client.\nm9 Alex: until late July quotes came from the legacy cache.\n";

const CONFIG: &str = r#"schema = 2
organisation = "alex"

[[repo]]
url = "https://example.test/acme/payments.git"
id  = "github.com/acme/payments"

[people.alex]

[agents.claude-code]
owner = "person:alex"

[agents.pinned]
owner   = "person:alex"
kind    = "ai"
model   = "example/pinned-1"
harness = "house"
"#;

/// A root with one source note in the private vault of `alex`, `person/alex`: the vault
/// a write by `alex`, or by `claude-code` or `pinned` acting for alex, goes to when it
/// names none (contract 7.3). `t.vault()` is the root narrowed to that vault.
fn root(dir: &Path) -> TestRoot {
    let t = TestRoot::with_config(dir, CONFIG).in_vault("person/alex");
    t.write_note(SOURCE, SOURCE_TEXT);
    t
}

/// The caller a test names with one word on a root with [`CONFIG`], as the start-up
/// flags give it (the rule of `testkit::caller`): `alex` is `--as person:alex`, and any
/// other name is that agent acting for alex, `--as agent:<name> --for person:alex`.
/// `None` for no name, and for a chain the config refuses, such as an agent that is not
/// listed.
fn as_agent(agent: Option<&str>) -> Option<&'static Caller> {
    let config = exograph::store::Config::parse(CONFIG).unwrap();
    let name = agent?;
    let caller = if config.people.contains_key(name) {
        caller_from_flags(&config, &format!("person:{name}"), None)
    } else {
        caller_from_flags(&config, &format!("agent:{name}"), Some("person:alex"))
    };
    Some(Box::leak(Box::new(caller.ok()?)))
}

fn writer(seq: u32) -> Writer<'static> {
    Writer {
        caller: as_agent(Some("claude-code")),
        session: SESSION,
        session_started: time("2026-11-30T21:00:00Z"),
        seq,
        client: Some("claude-code 2.1.332"),
        now: time("2026-11-30T22:14:05Z"),
        today: date("2026-11-30"),
    }
}

fn request(value: Value) -> AppendRequest {
    serde_json::from_value(value).unwrap()
}

/// One valid observation, citing the source note.
fn observation(text: &str) -> Value {
    json!({ "category": "fact", "text": text, "provenance": "stated",
            "sources": [{ "title": "Pricing review 2026-11-28", "at": "m4" }] })
}

fn append(t: &TestRoot, writer: &Writer<'_>, value: Value) -> Result<AppendResult, Error> {
    vault::append(&t.root, writer, &request(value), &ReadSet::default(), false)
}

fn note_text(root: &Root, note: &str) -> String {
    std::fs::read_to_string(root.vault_dir().join(note)).unwrap()
}

fn checksum_of(root: &Root, note: &str) -> String {
    note_checksum(&std::fs::read(root.vault_dir().join(note)).unwrap())
}

/// Every line of every write-log file, parsed.
fn log_lines(root: &Root) -> Vec<Value> {
    files_under(&root.writes_dir())
        .values()
        .flat_map(|bytes| {
            String::from_utf8(bytes.clone())
                .unwrap()
                .lines()
                .map(|l| serde_json::from_str(l).unwrap())
                .collect::<Vec<Value>>()
        })
        .collect()
}

/// Every file of the root's vaults: all of `vaults/`, which holds the test's own vault
/// and is where a write could create another.
fn vault_files(t: &TestRoot) -> BTreeMap<String, Vec<u8>> {
    files_under(&t.root.vaults_dir())
}

/// Asserts that a call fails with `code` and writes nothing at all.
fn assert_nothing_written(t: &TestRoot, writer: &Writer<'_>, value: Value, code: &str) -> Error {
    let before = vault_files(t);
    let err = append(t, writer, value.clone()).expect_err(&format!("{value} must fail"));
    assert_eq!(err.code(), code, "{value}: {err}");
    assert_eq!(vault_files(t), before, "{value} failed and still wrote");
    err
}

// ---------------------------------------------------------------------------
// What a write leaves behind
// ---------------------------------------------------------------------------

/// The contract's own example, end to end: its two lines, its author, its log entry.
#[test]
fn a_new_note_its_author_record_and_its_log_line() {
    let tmp = tempfile::tempdir().unwrap();
    let t = root(&tmp.path().join("root"));
    let anchor =
        format!("code://github.com/acme/payments/src/price.rs#PricingClient.price@{COMMIT}");
    let read_set = ReadSet {
        code: vec![anchor.clone()],
        commits: vec![format!("code://github.com/acme/payments@{COMMIT}")],
        notes: vec![NoteRead {
            vault: String::new(),
            path: SOURCE.into(),
            checksum: note_checksum(SOURCE_TEXT.as_bytes()),
        }],
        tools: BTreeMap::from([("search".to_string(), 7), ("read".to_string(), 4)]),
    };
    let call = request(json!({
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
        "relations": [{ "type": "depends_on", "target": "Claims Intake" }]
    }));
    let result = vault::append(&t.root, &writer(3), &call, &read_set, true).unwrap();

    let decision = format!(
        "- [decision] Price lookups go through {anchor} #inferred (by:claude-code@5d4553b9 2026-11-30) src:[[Pricing review 2026-11-28]] @m4 (2026-11-28)"
    );
    let status = "- [status] @effective[2026-06-10,2026-07-27) Quotes were served from the legacy cache #stated (by:claude-code@5d4553b9 2026-11-30) src:[[Pricing review 2026-11-28]] @m9 (2026-07-27)";
    let relation = "- depends_on [[Claims Intake]]";
    let expected = format!(
        "---\ntitle: Pricing\ntype: project\nderived: true\nauthor: claude-code\ncreated: 2026-11-30\n---\n# Pricing\n\n## Observations\n\n{decision}\n{status}\n\n## Relations\n\n{relation}\n"
    );
    assert_eq!(note_text(&t.vault(), "projects/pricing.md"), expected);

    // The result: where the lines landed, who wrote them, and the note's new checksum.
    assert_eq!(result.note, "projects/pricing.md");
    assert_eq!(result.checksum, note_checksum(expected.as_bytes()));
    assert_eq!(result.write_id, format!("{SESSION}.3"));
    assert_eq!(
        result
            .written
            .iter()
            .map(|w| (w.line, w.line_id.clone()))
            .collect::<Vec<_>>(),
        [
            (12, line_id(&decision)),
            (13, line_id(status)),
            (17, line_id(relation))
        ],
        "each line where it landed, with its id"
    );
    for written in &result.written {
        let line = expected.lines().nth(written.line as usize - 1).unwrap();
        assert_eq!(line_id(line), written.line_id);
    }
    assert_eq!(
        result.text.as_deref(),
        Some(&[decision.clone(), status.to_string(), relation.to_string()][..])
    );
    assert_eq!(result.served.as_ref(), Some(&read_set));
    let author = &result.author;
    assert_eq!(
        author.id, "5d4553b9",
        "the author of contract 5.1, as a version 2 record (contract 7.5)"
    );
    assert_eq!(
        (author.kind, author.origin),
        (AuthorKind::Ai, AuthorOrigin::Record)
    );
    assert_eq!(author.model_trust, Some(Trust::ClientReported));
    assert_eq!(author.harness.as_deref(), Some("claude-code 2.1.332"));
    assert_eq!(author.harness_trust, Some(Trust::ClientReported));
    assert_eq!(
        vault::session_author(
            &t.root,
            as_agent(Some("claude-code")),
            Some("anthropic/claude-fable-5-2"),
            Some("claude-code 2.1.332")
        )
        .unwrap(),
        *author
    );

    // The author record of contract 5.1, byte for byte.
    assert_eq!(
        note_text(&t.vault(), ".exograph/authors/5d4553b9.md"),
        "---\ntype: author\nid: 5d4553b9\nkind: ai\nactor: agent:claude-code\nchain: person:alex > agent:claude-code\nowners: agent:claude-code=person:alex\nidentity_trust: local\nmodel: anthropic/claude-fable-5-2\nmodel_trust: client-reported\nharness: claude-code 2.1.332\nharness_trust: client-reported\ncreated: 2026-11-30\n---\n"
    );

    // The log: one file for the session, in the month it started, one object per line.
    let log = note_text(
        &t.vault(),
        &format!(".exograph/writes/2026-11/{SESSION}.jsonl"),
    );
    assert_eq!(log.matches('\n').count(), 1);
    let entry: Value = serde_json::from_str(&log).unwrap();
    assert_eq!(
        entry,
        json!({
            "v": 1,
            "id": format!("{SESSION}.3"),
            // The first write to the vault (contract 5.2).
            "order": 1,
            "time": "2026-11-30T22:14:05Z",
            "session": SESSION,
            "author": "5d4553b9",
            "vault": "person/alex",
            "note": "projects/pricing.md",
            "before": null,
            "after": result.checksum,
            "lines": [decision, status, relation],
            "served": {
                "code": [anchor],
                "commits": [format!("code://github.com/acme/payments@{COMMIT}")],
                "notes": [{ "path": SOURCE, "checksum": note_checksum(SOURCE_TEXT.as_bytes()) }],
                "tools": { "read": 4, "search": 7 }
            }
        })
    );
    // Nothing else is in the vault: no lock, no temporary file.
    assert_eq!(
        files_under(&t.vault().vault_dir())
            .into_keys()
            .collect::<Vec<_>>(),
        [
            ".exograph/authors/5d4553b9.md".to_string(),
            format!(".exograph/writes/2026-11/{SESSION}.jsonl"),
            "projects/pricing.md".to_string(),
            SOURCE.to_string(),
        ]
    );
    // Concise: no text and no read-set in the answer; the log has them all the same.
    let concise = append(
        &t,
        &writer(4),
        json!({
            "note": "projects/pricing.md", "expected_checksum": result.checksum,
            "observations": [observation("A second call")]
        }),
    )
    .unwrap();
    assert!(concise.text.is_none() && concise.served.is_none());
    assert_eq!(concise.written[0].line, 14);
    assert_eq!(log_lines(&t.vault()).len(), 2);
    assert_eq!(log_lines(&t.vault())[1]["before"], json!(result.checksum));
}

#[test]
fn appending_changes_no_existing_byte() {
    let tmp = tempfile::tempdir().unwrap();
    let t = root(&tmp.path().join("root"));
    // A note as a person left it: relations first, odd spacing, a fenced block that
    // looks like a section, no line end at the end of the file.
    let original = "---\ntitle: \"Claims\n  Intake\"\ntags: [a, b]\n---\n# Claims Intake\n\n\n## Relations\n- owned_by [[Sam]]\n\n```\n## Observations\n```\n\n## Observations\n\n   - [fact] indented by hand   \n\n## Later\n\ntrailing text";
    t.write_note("projects/claims-intake.md", original);
    let result = append(&t, &writer(1), json!({
        "note": "projects/claims-intake.md",
        "expected_checksum": note_checksum(original.as_bytes()),
        "model": "anthropic/claude-fable-5-2",
        "observations": [observation("First new line"), observation("Second new line")],
        "relations": [{ "type": "depends_on", "target": "Pricing" }, { "type": "part_of", "target": "Claims" }]
    }))
    .unwrap();
    let text = note_text(&t.vault(), "projects/claims-intake.md");
    let stamp = "#stated (by:claude-code@5d4553b9 2026-11-30) src:[[Pricing review 2026-11-28]] @m4 (2026-11-30)";
    assert_eq!(
        text,
        format!(
            "---\ntitle: \"Claims\n  Intake\"\ntags: [a, b]\n---\n# Claims Intake\n\n\n## Relations\n- owned_by [[Sam]]\n\n```\n## Observations\n```\n- depends_on [[Pricing]]\n- part_of [[Claims]]\n\n## Observations\n\n   - [fact] indented by hand   \n- [fact] First new line {stamp}\n- [fact] Second new line {stamp}\n\n## Later\n\ntrailing text"
        )
    );
    // Remove the inserted lines and the original is back, byte for byte.
    let removed: String = text
        .split_inclusive('\n')
        .filter(|l| !l.contains("new line") && !l.contains("depends_on") && !l.contains("part_of"))
        .collect();
    assert_eq!(removed, original);
    // The end of the Relations section is after the fenced block, which belongs to it.
    // The reported line numbers are those of the note as it is now, although the
    // relations were inserted above the observations.
    assert_eq!(
        result.written.iter().map(|w| w.line).collect::<Vec<_>>(),
        [21, 22, 15, 16]
    );
    for written in &result.written {
        assert_eq!(
            line_id(text.lines().nth(written.line as usize - 1).unwrap()),
            written.line_id
        );
    }
    assert_eq!(result.checksum, note_checksum(text.as_bytes()));

    // A note with neither section gets both at its end, observations first.
    t.write_note("plain.md", "Just prose, no heading.");
    let result = append(
        &t,
        &writer(2),
        json!({
            "note": "plain.md", "expected_checksum": checksum_of(&t.vault(), "plain.md"),
            "model": "anthropic/claude-fable-5-2",
            "observations": [observation("Only line")],
            "relations": [{ "type": "about", "target": "Pricing" }]
        }),
    )
    .unwrap();
    assert_eq!(
        note_text(&t.vault(), "plain.md"),
        format!(
            "Just prose, no heading.\n\n## Observations\n\n- [fact] Only line {stamp}\n\n## Relations\n\n- about [[Pricing]]\n"
        )
    );
    assert_eq!(
        result.written.iter().map(|w| w.line).collect::<Vec<_>>(),
        [5, 9]
    );

    // Windows line ends are kept for the new lines.
    t.write_note(
        "crlf.md",
        "# Windows\r\n\r\n## Observations\r\n\r\n- [fact] old\r\n",
    );
    append(
        &t,
        &writer(3),
        json!({
            "note": "crlf.md", "expected_checksum": checksum_of(&t.vault(), "crlf.md"),
            "model": "anthropic/claude-fable-5-2",
            "observations": [observation("New")]
        }),
    )
    .unwrap();
    assert_eq!(
        note_text(&t.vault(), "crlf.md"),
        format!("# Windows\r\n\r\n## Observations\r\n\r\n- [fact] old\r\n- [fact] New {stamp}\r\n")
    );

    // Bytes that are not UTF-8 stay as they are.
    let mut odd = b"# Caf\xe9\n\n## Observations\n\n- [fact] \xff\xfe\n".to_vec();
    std::fs::write(t.vault().vault_dir().join("odd.md"), &odd).unwrap();
    append(
        &t,
        &writer(4),
        json!({
            "note": "odd.md", "expected_checksum": note_checksum(&odd),
            "model": "anthropic/claude-fable-5-2",
            "observations": [observation("New")]
        }),
    )
    .unwrap();
    odd.extend_from_slice(format!("- [fact] New {stamp}\n").as_bytes());
    assert_eq!(
        std::fs::read(t.vault().vault_dir().join("odd.md")).unwrap(),
        odd
    );

    // An empty file is a note too.
    t.write_note("empty.md", "");
    append(
        &t,
        &writer(5),
        json!({
            "note": "empty.md", "expected_checksum": note_checksum(b""),
            "relations": [{ "type": "about", "target": "Pricing" }]
        }),
    )
    .unwrap();
    assert_eq!(
        note_text(&t.vault(), "empty.md"),
        "## Relations\n\n- about [[Pricing]]\n"
    );
}

#[test]
fn a_title_is_written_as_given_and_quoted_only_where_yaml_needs_it() {
    let tmp = tempfile::tempdir().unwrap();
    let t = root(&tmp.path().join("root"));
    append(
        &t,
        &writer(1),
        json!({
            "note": "deep/er/dir/q3.md", "title": "  Q3: plans #1  ",
            "relations": [{ "type": "about", "target": "Pricing" }]
        }),
    )
    .unwrap();
    let text = note_text(&t.vault(), "deep/er/dir/q3.md");
    assert_eq!(
        text,
        "---\ntitle: \"Q3: plans #1\"\ntype: note\nderived: true\nauthor: claude-code\ncreated: 2026-11-30\n---\n# Q3: plans #1\n\n## Relations\n\n- about [[Pricing]]\n"
    );
    // And it reads back as the title that was given.
    let parsed = vault::parse_note("deep/er/dir/q3.md", text.as_bytes(), &[]);
    assert_eq!(parsed.title, "Q3: plans #1");
    assert_eq!(parsed.type_.as_deref(), Some("note"));
    assert_eq!(parsed.author.as_deref(), Some("claude-code"));
}

/// A line that replaces another is written `[supersedes]`, also when it is asked for by
/// the older name `superseded` (contract 4.4).
#[test]
fn a_replacing_line_is_written_supersedes_under_either_name() {
    let tmp = tempfile::tempdir().unwrap();
    let t = root(&tmp.path().join("root"));
    let first = append(
        &t,
        &writer(1),
        json!({ "note": "pins.md", "title": "Pins",
                "observations": [observation("Kestrel pins gson 2.12.0")] }),
    )
    .unwrap();
    let id = first.written[0].line_id.clone();
    let mut checksum = first.checksum;
    for (seq, category) in [(2, "superseded"), (3, "supersedes")] {
        let mut line = observation(&format!("Kestrel pins gson 2.13.0 [[Pins#^{id}]]"));
        line["category"] = json!(category);
        let done = append(
            &t,
            &writer(seq),
            json!({ "note": "pins.md", "expected_checksum": checksum, "observations": [line] }),
        )
        .unwrap();
        checksum = done.checksum;
    }
    let text = note_text(&t.vault(), "pins.md");
    let written: Vec<&str> = text
        .lines()
        .filter(|l| l.contains("2.13.0"))
        .map(|l| &l[..14])
        .collect();
    assert_eq!(written, ["- [supersedes]", "- [supersedes]"], "{text}");
}

// ---------------------------------------------------------------------------
// The checksum guard
// ---------------------------------------------------------------------------

#[test]
fn a_write_must_present_the_checksum_of_the_note_as_it_is() {
    let tmp = tempfile::tempdir().unwrap();
    let t = root(&tmp.path().join("root"));
    let created = append(
        &t,
        &writer(1),
        json!({
            "note": "a.md", "title": "A", "observations": [observation("One")]
        }),
    )
    .unwrap();
    let lines = json!([observation("Two")]);

    // An older checksum: stale, and the error carries the current one.
    let stale = format!("sha256:{}", "0".repeat(64));
    let err = assert_nothing_written(
        &t,
        &writer(2),
        json!({ "note": "a.md", "expected_checksum": stale, "observations": lines }),
        "stale_checksum",
    );
    assert_eq!(err.to_json()["error"]["checksum"], json!(created.checksum));
    // No checksum for a note that exists: the same answer.
    let err = assert_nothing_written(
        &t,
        &writer(2),
        json!({ "note": "a.md", "observations": lines }),
        "stale_checksum",
    );
    assert_eq!(err.to_json()["error"]["checksum"], json!(created.checksum));
    // The current one, taken from the error: accepted.
    let Error::StaleChecksum { checksum, .. } = err else {
        panic!()
    };
    let second = append(
        &t,
        &writer(2),
        json!({ "note": "a.md", "expected_checksum": checksum, "observations": lines }),
    )
    .unwrap();
    assert_ne!(second.checksum, created.checksum);
    // The checksum the first call returned is stale now.
    assert_nothing_written(
        &t,
        &writer(3),
        json!({ "note": "a.md", "expected_checksum": created.checksum, "observations": lines }),
        "stale_checksum",
    );
    // A hand edit makes every earlier checksum stale, and the error carries the
    // checksum of the file as it is now.
    std::fs::write(
        t.vault().vault_dir().join("a.md"),
        note_text(&t.vault(), "a.md") + "\nedited\n",
    )
    .unwrap();
    let err = assert_nothing_written(
        &t,
        &writer(3),
        json!({ "note": "a.md", "expected_checksum": second.checksum, "observations": lines }),
        "stale_checksum",
    );
    assert_eq!(
        err.to_json()["error"]["checksum"],
        json!(checksum_of(&t.vault(), "a.md"))
    );

    // A checksum for a note that does not exist, and one that is not a checksum.
    assert_nothing_written(
        &t,
        &writer(3),
        json!({ "note": "b.md", "expected_checksum": stale, "title": "B", "observations": lines }),
        "not_found",
    );
    for bad in [
        "",
        "sha256:abc",
        "md5:00",
        &"0".repeat(64),
        &format!("sha256:{}", "G".repeat(64)),
    ] {
        let err = assert_nothing_written(
            &t,
            &writer(3),
            json!({ "note": "a.md", "expected_checksum": bad, "observations": lines }),
            "invalid_argument",
        );
        assert_eq!(err.to_json()["error"]["field"], "expected_checksum");
    }
}

// ---------------------------------------------------------------------------
// Refusals
// ---------------------------------------------------------------------------

/// A closing server (its root's write gate closed) makes no write: one that takes the
/// write lock after the gate closed refuses before it writes anything, as `internal`.
/// A write already under way is waited for by the close.
#[test]
fn a_write_after_the_server_closes_its_writes_refuses_and_writes_nothing() {
    let tmp = tempfile::tempdir().unwrap();
    let t = root(tmp.path());
    let fine = append(
        &t,
        &writer(1),
        json!({"note": "before.md", "title": "Before", "observations": [observation("before")]}),
    );
    assert!(fine.is_ok(), "{fine:?}");

    // A write under way holds its turn; the close waits for it, then gives up.
    let turn = t.root.writes().enter().expect("the gate is open");
    let waited = std::time::Instant::now();
    assert_eq!(
        t.root.writes().close(std::time::Duration::from_millis(200)),
        1
    );
    assert!(waited.elapsed() >= std::time::Duration::from_millis(200));
    assert!(t.root.writes().is_closed());
    drop(turn);
    assert_eq!(t.root.writes().close(std::time::Duration::from_secs(60)), 0);

    // A clone of the root, as each session of a server holds, shares the gate.
    let session_root = t.root.clone();
    assert!(session_root.writes().enter().is_none());
    let err = assert_nothing_written(
        &t,
        &writer(2),
        json!({"note": "after.md", "title": "After", "observations": [observation("after")]}),
        "internal",
    );
    assert!(err.to_string().contains("closing"), "{err}");
    let err = assert_nothing_written(
        &t,
        &writer(2),
        json!({"note": "before.md", "observations": [observation("more")]}),
        "internal",
    );
    assert!(err.to_string().contains("closing"), "{err}");
    assert_eq!(log_lines(&t.vault()).len(), 1);

    // Another opening of the root, as the next server makes, writes again.
    let reopened = Root::open(t.root.dir()).unwrap();
    let again = vault::append(
        &reopened,
        &writer(3),
        &request(
            json!({"note": "before.md", "observations": [observation("again")],
                        "expected_checksum": checksum_of(&t.vault(), "before.md")}),
        ),
        &ReadSet::default(),
        false,
    );
    assert!(again.is_ok(), "{again:?}");
}

#[test]
fn targets_outside_the_writable_vault_are_refused() {
    let tmp = tempfile::tempdir().unwrap();
    let t = root(&tmp.path().join("root"));
    let outside = tmp.path().join("outside");
    std::fs::create_dir_all(&outside).unwrap();
    std::fs::write(outside.join("victim.md"), "# Victim\n").unwrap();
    t.write_note("projects/real.md", "# Real\n");
    #[cfg(unix)]
    {
        let vault = t.vault().vault_dir();
        std::os::unix::fs::symlink(&outside, vault.join("escape")).unwrap();
        std::os::unix::fs::symlink(outside.join("victim.md"), vault.join("projects/link.md"))
            .unwrap();
        std::os::unix::fs::symlink(vault.join("sources"), vault.join("alias")).unwrap();
        std::os::unix::fs::symlink(
            vault.join("projects/real.md"),
            vault.join("projects/inner-link.md"),
        )
        .unwrap();
    }
    let mut targets = vec![
        "sources/new.md",
        SOURCE,
        "sources/deep/er/new.md",
        "Sources/new.md",
        ".exograph/authors/00000000.md",
        ".exograph/writes/2026-11/x.md",
        ".git/note.md",
        "projects/.hidden/note.md",
        "../outside/victim.md",
        "projects/../../outside/victim.md",
        "projects/../sources/new.md",
        "./projects/a.md",
        "projects//a.md",
        "/etc/exograph-test.md",
        "projects/note.txt",
        "projects/note",
        "projects/",
        "projects/real.md/child.md",
        "",
        "a\\b.md",
        "line\nbreak.md",
    ];
    if cfg!(unix) {
        targets.extend([
            "escape/victim.md",
            "escape/new.md",
            "projects/link.md",
            "alias/new.md",
            "projects/inner-link.md",
        ]);
    }
    let abs = outside.join("victim.md").to_string_lossy().into_owned();
    targets.push(&abs);
    for note in targets {
        for extra in [
            json!({ "title": "T" }),
            json!({}),
            json!({ "expected_checksum": note_checksum(b"# Victim\n") }),
        ] {
            let mut call =
                json!({ "note": note, "relations": [{ "type": "about", "target": "X" }] });
            call.as_object_mut()
                .unwrap()
                .extend(extra.as_object().unwrap().clone());
            assert_nothing_written(&t, &writer(1), call, "refused");
        }
    }
    assert_eq!(
        std::fs::read_to_string(outside.join("victim.md")).unwrap(),
        "# Victim\n"
    );
    assert_eq!(
        files_under(&outside).len(),
        1,
        "nothing was created outside the vault"
    );
    assert!(!t.vault().vault_dir().join("Sources").exists() || cfg!(target_os = "macos"));
    assert!(log_lines(&t.vault()).is_empty() && !t.vault().authors_dir().exists());
}

/// A schema-2 root (contract 7): the organisation of `eval/compare/facts.py`, plus an
/// agent whose ceiling leaves out `org`.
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

[agents.team-only]
owner   = "team:platform"
ceiling = ["team"]
"#;

fn local(chain: &str) -> Caller {
    Caller::local(Chain::parse(chain).unwrap())
}

/// A write to `vault: "org"` of a schema-2 root lands in `vaults/org`: the author is a
/// version 2 record of the whole chain, and the log names the vault.
#[test]
fn a_schema_2_root_writes_into_its_org_vault_as_the_chain() {
    let tmp = tempfile::tempdir().unwrap();
    let t = TestRoot::with_config(tmp.path().join("root"), ORG);
    t.write_note(SOURCE, SOURCE_TEXT);
    assert_eq!(t.root.vault_dir(), t.root.dir().join("vaults/org"));
    let caller = local("person:alice > agent:alice-assistant > agent:review-bot");
    let w = Writer {
        caller: Some(&caller),
        ..writer(1)
    };
    let result = append(
        &t,
        &w,
        json!({ "vault": "org", "note": "a.md", "title": "A", "observations": [observation("One")] }),
    )
    .unwrap();
    assert_eq!(result.vault, "org");
    let author = &result.author;
    assert_eq!(author.actor, "agent:review-bot");
    assert_eq!(
        author.chain,
        ["person:alice", "agent:alice-assistant", "agent:review-bot"]
    );
    assert_eq!(author.owners["agent:alice-assistant"], "person:alice");
    assert_eq!(author.owners["agent:review-bot"], "team:platform");
    assert_eq!(author.identity_trust, IdentityTrust::Local);
    // The stamp names the actor, as in version 1.
    assert!(
        note_text(&t.root, "a.md").contains(&format!("(by:review-bot@{} 2026-11-30)", author.id))
    );
    assert!(t.root.dir().join("vaults/org/a.md").is_file());
    let record = note_text(&t.root, &format!(".exograph/authors/{}.md", author.id));
    assert!(
        record.contains("chain: person:alice > agent:alice-assistant > agent:review-bot\n"),
        "{record}"
    );
    let log = log_lines(&t.root);
    assert_eq!(log.len(), 1);
    assert_eq!(log[0]["vault"], "org");
    assert!(
        log[0].get("credential").is_none(),
        "no credential over stdio"
    );

    // A credential's id goes into the log.
    let hosted = Caller {
        credential: Some("c0ffee000001".into()),
        trust: IdentityTrust::Credential,
        ..local("agent:juno")
    };
    let w = Writer {
        caller: Some(&hosted),
        ..writer(2)
    };
    let result = append(
        &t,
        &w,
        json!({ "vault": "org", "note": "b.md", "title": "B", "observations": [observation("Two")] }),
    )
    .unwrap();
    assert_eq!(result.author.identity_trust, IdentityTrust::Credential);
    let log = log_lines(&t.root);
    let entry = log.iter().find(|e| e["note"] == "b.md").unwrap();
    assert_eq!(entry["credential"], "c0ffee000001");
}

/// `note_append` refuses, before anything else, a caller that may not write to the
/// vault written, and a chain that reaches nothing.
#[test]
fn a_caller_that_may_not_write_to_the_vault_is_refused() {
    let tmp = tempfile::tempdir().unwrap();
    let t = TestRoot::with_config(tmp.path().join("root"), ORG);
    t.write_note(SOURCE, SOURCE_TEXT);
    let call = json!({ "vault": "org", "note": "a.md", "title": "A", "observations": [observation("One")] });
    for (chain, needle) in [
        // Its ceiling leaves out org: it reaches team/platform and nothing else.
        (
            "person:alice > agent:team-only",
            "may not write to vault org",
        ),
        // An agent owned by a team acts only for people in it.
        ("person:bob > agent:juno", "may not act for person:bob"),
        // An agent owned by a person acts only for that person.
        (
            "person:bob > agent:alice-assistant",
            "acts only for that person",
        ),
        // Nobody the config holds.
        ("person:carol", "not under [people]"),
    ] {
        let caller = local(chain);
        let w = Writer {
            caller: Some(&caller),
            ..writer(1)
        };
        let err = assert_nothing_written(&t, &w, call.clone(), "refused");
        assert!(err.to_string().contains(needle), "{chain}: {err}");
    }
    // Before anything else: even a call that is broken in other ways is refused.
    let caller = local("person:alice > agent:team-only");
    let w = Writer {
        caller: Some(&caller),
        ..writer(1)
    };
    assert_nothing_written(
        &t,
        &w,
        json!({ "vault": "org", "note": "sources/x.md" }),
        "refused",
    );
    // The same chain without the narrowing agent writes.
    let caller = local("person:alice");
    let w = Writer {
        caller: Some(&caller),
        ..writer(1)
    };
    assert_eq!(append(&t, &w, call).unwrap().author.chain, ["person:alice"]);
}

#[test]
fn only_a_listed_agent_writes() {
    let tmp = tempfile::tempdir().unwrap();
    let t = root(&tmp.path().join("root"));
    let call = json!({ "note": "a.md", "title": "A", "observations": [observation("One")] });
    // The start-up flags give no caller for no name, for an agent that is not listed
    // (`stranger`, and the kit's agent, which this config lacks) and for text that is
    // no agent name. Without a caller nothing is written.
    for agent in [
        None,
        Some("stranger"),
        Some(""),
        Some("Claude-Code"),
        Some(AGENT),
    ] {
        assert!(as_agent(agent).is_none(), "{agent:?}");
        let w = Writer {
            caller: as_agent(agent),
            ..writer(1)
        };
        let err = assert_nothing_written(&t, &w, call.clone(), "refused");
        assert!(err.to_string().contains("agent"), "{err}");
        assert_eq!(
            vault::session_author(&t.root, as_agent(agent), None, None)
                .unwrap_err()
                .code(),
            "refused"
        );
    }
    // A chain that holds an agent the config does not list, however a caller came by
    // it, reaches nothing: its write is refused, and the refusal says why.
    for agent in ["stranger", AGENT] {
        let caller = local(&format!("person:alex > agent:{agent}"));
        let w = Writer {
            caller: Some(&caller),
            ..writer(1)
        };
        let err = assert_nothing_written(&t, &w, call.clone(), "refused");
        assert!(
            err.to_string().contains("not listed under [agents]"),
            "{err}"
        );
        assert_eq!(
            vault::session_author(&t.root, Some(&caller), None, None)
                .unwrap_err()
                .code(),
            "refused"
        );
    }
    // Text that is no agent name is in no chain at all.
    for agent in ["", "Claude-Code"] {
        assert!(
            Chain::parse(&format!("person:alex > agent:{agent}")).is_err(),
            "{agent:?}"
        );
    }
    // The refusal comes before anything else is looked at.
    let w = Writer {
        caller: None,
        ..writer(1)
    };
    assert_nothing_written(&t, &w, json!({ "note": "sources/x.md" }), "refused");
    assert_nothing_written(
        &t,
        &w,
        json!({ "note": "a.md", "expected_checksum": "nonsense" }),
        "refused",
    );
    assert!(!t.vault().vault_dir().join("a.md").exists());
}

// ---------------------------------------------------------------------------
// Arguments and lines
// ---------------------------------------------------------------------------

#[test]
fn broken_calls_are_invalid_arguments() {
    let tmp = tempfile::tempdir().unwrap();
    let t = root(&tmp.path().join("root"));
    t.write_note("exists.md", "# Exists\n");
    let checksum = checksum_of(&t.vault(), "exists.md");
    let one = json!([observation("One")]);
    let many: Vec<Value> = (0..51).map(|i| observation(&format!("Line {i}"))).collect();
    let many_relations: Vec<Value> = (0..51)
        .map(|i| json!({ "type": "about", "target": format!("N{i}") }))
        .collect();
    for (call, field) in [
        (json!({ "note": "new.md", "title": "T" }), "observations"),
        (
            json!({ "note": "new.md", "title": "T", "observations": [], "relations": [] }),
            "observations",
        ),
        (
            json!({ "note": "new.md", "title": "T", "observations": many }),
            "observations",
        ),
        (
            json!({ "note": "new.md", "title": "T", "relations": many_relations }),
            "relations",
        ),
        (json!({ "note": "new.md", "observations": one }), "title"),
        (
            json!({ "note": "new.md", "title": "", "observations": one }),
            "title",
        ),
        (
            json!({ "note": "new.md", "title": "   ", "observations": one }),
            "title",
        ),
        (
            json!({ "note": "new.md", "title": "two\nlines", "observations": one }),
            "title",
        ),
        (
            json!({ "note": "new.md", "title": "T", "type": "a\tb", "observations": one }),
            "type",
        ),
        (
            json!({ "note": "exists.md", "expected_checksum": checksum, "title": "T", "observations": one }),
            "title",
        ),
        (
            json!({ "note": "exists.md", "expected_checksum": checksum, "type": "project", "observations": one }),
            "type",
        ),
        (
            json!({ "note": "new.md", "title": "T", "model": "no-slash", "observations": one }),
            "model",
        ),
        (
            json!({ "note": "new.md", "title": "T", "model": "a/b\nkind: human", "observations": one }),
            "model",
        ),
    ] {
        let err = assert_nothing_written(&t, &writer(1), call.clone(), "invalid_argument");
        assert_eq!(err.to_json()["error"]["field"], field, "{call}");
    }
    // Fifty of each is allowed.
    let mut fifty = many.clone();
    fifty.pop();
    let result = append(
        &t,
        &writer(1),
        json!({ "note": "new.md", "title": "T", "observations": fifty }),
    )
    .unwrap();
    assert_eq!(result.written.len(), 50);
    assert_eq!(result.written[49].line, result.written[0].line + 49);
}

#[test]
fn a_line_that_fails_validation_is_named_by_its_index() {
    let tmp = tempfile::tempdir().unwrap();
    let t = root(&tmp.path().join("root"));
    t.write_note(
        "projects/derived.md",
        "---\ntitle: Derived note\n---\n# Derived note\n",
    );
    let anchor = format!("code://github.com/acme/payments/src/a.rs#f@{COMMIT}");
    let obs = |patch: Value| {
        let mut o = observation("Fine");
        for (k, v) in patch.as_object().unwrap() {
            if v.is_null() {
                o.as_object_mut().unwrap().remove(k);
            } else {
                o[k] = v.clone();
            }
        }
        o
    };
    let long = "x".repeat(2001);
    let cases: Vec<(Value, &str)> = vec![
        // category
        (obs(json!({ "category": "" })), "category"),
        (obs(json!({ "category": "Decision" })), "category"),
        (obs(json!({ "category": "open question" })), "category"),
        (obs(json!({ "category": "2nd" })), "category"),
        (obs(json!({ "category": "a]b" })), "category"),
        (obs(json!({ "category": "x" })), "checkbox"),
        // text
        (obs(json!({ "text": "" })), "empty"),
        (obs(json!({ "text": "   " })), "empty"),
        (obs(json!({ "text": "two\nlines" })), "line break"),
        (obs(json!({ "text": "carriage\rreturn" })), "line break"),
        (obs(json!({ "text": long })), "longer"),
        // tokens the server writes itself
        (obs(json!({ "text": "It is so #stated" })), "provenance tag"),
        (
            obs(json!({ "text": "#hunch at the start" })),
            "provenance tag",
        ),
        (
            obs(json!({ "text": "Signed (by:alex 2026-01-01) by hand" })),
            "stamp",
        ),
        (
            obs(json!({ "text": "Signed (by:alex@2911fed2 2026-01-01)" })),
            "stamp",
        ),
        (obs(json!({ "text": "Half a stamp (by:someone" })), "stamp"),
        (
            obs(json!({ "text": "Cited src:[[Pricing review 2026-11-28]] @m4" })),
            "src: citation",
        ),
        (
            obs(json!({ "text": "Ends with a date (2026-11-28)" })),
            "closing (date)",
        ),
        (
            obs(json!({ "text": "Ends with a year (2026)  " })),
            "closing (date)",
        ),
        (
            obs(json!({ "text": "Mine (unsourced - owner fiat, me)" })),
            "unsourced",
        ),
        (
            obs(json!({ "text": "@effective:2026-01-01 Live" })),
            "@effective",
        ),
        (
            obs(json!({ "text": "Live @effective[2026-01-01,) now" })),
            "@effective",
        ),
        // anchors
        (
            obs(json!({ "text": "See code://github.com/acme/payments/src/a.rs" })),
            "not well formed",
        ),
        (
            obs(json!({ "text": "See code://github.com/acme/payments/src/a.rs@main" })),
            "not well formed",
        ),
        (
            obs(json!({ "text": "See code://github.com/acme/payments/src/a.rs@4f2a9c0" })),
            "full commit",
        ),
        // dates
        (obs(json!({ "date": "yesterday" })), "date"),
        (obs(json!({ "date": "2026-02-30" })), "date"),
        (
            obs(json!({ "effective_from": "2026-13" })),
            "effective_from",
        ),
        (
            obs(json!({ "effective_to": "2026-07-27" })),
            "needs effective_from",
        ),
        (
            obs(json!({ "effective_from": "2026-07-27", "effective_to": "2026-07-27" })),
            "later than",
        ),
        (
            obs(json!({ "effective_from": "2026-07", "effective_to": "2026-06-30" })),
            "later than",
        ),
        // evidence
        (obs(json!({ "sources": null })), "no evidence"),
        (obs(json!({ "sources": [] })), "no evidence"),
        (
            obs(json!({ "sources": [{ "title": "Derived note" }] })),
            "derived note",
        ),
        (
            obs(json!({ "sources": [{ "title": "projects/derived.md" }] })),
            "derived note",
        ),
        (
            obs(json!({ "sources": [{ "title": "No such note" }] })),
            "does not name a note",
        ),
        (
            obs(
                json!({ "sources": [{ "title": "Pricing review 2026-11-28" }, { "title": "Derived note" }] }),
            ),
            "derived note",
        ),
        (obs(json!({ "sources": [{ "title": "" }] })), "source"),
        (obs(json!({ "sources": [{ "title": "A]]B" }] })), "source"),
        (
            obs(json!({ "sources": [{ "title": "Pricing review 2026-11-28", "at": "page 4" }] })),
            "at",
        ),
        (
            obs(json!({ "sources": [{ "title": "Pricing review 2026-11-28", "at": "2026-11" }] })),
            "at",
        ),
        (obs(json!({ "unsourced": "standup" })), "not both"),
        (
            obs(json!({ "sources": null, "unsourced": "  " })),
            "unsourced",
        ),
        (
            obs(json!({ "sources": null, "unsourced": "a (b)" })),
            "unsourced",
        ),
        (
            obs(json!({ "sources": null, "unsourced": "two\nlines" })),
            "unsourced",
        ),
    ];
    for (bad, reason) in &cases {
        // The bad line is the third observation: index 2.
        let call = json!({
            "note": "new.md", "title": "T",
            "observations": [observation("Good"), observation("Also good"), bad],
            "relations": [{ "type": "about", "target": "Pricing" }]
        });
        let err = assert_nothing_written(&t, &writer(1), call, "invalid_line");
        let json = err.to_json();
        assert_eq!(json["error"]["index"], 2, "{bad}");
        let said = json["error"]["reason"].as_str().unwrap();
        assert!(
            said.contains(reason),
            "{bad}: expected {reason:?} in {said:?}"
        );
    }
    // Relations are counted after the observations.
    for (bad, reason) in [
        (json!({ "type": "Depends", "target": "X" }), "relation type"),
        (
            json!({ "type": "depends-on", "target": "X" }),
            "relation type",
        ),
        (json!({ "type": "", "target": "X" }), "relation type"),
        (json!({ "type": "about", "target": "" }), "relation target"),
        (
            json!({ "type": "about", "target": "A]] and [[B" }),
            "relation target",
        ),
        (
            json!({ "type": "about", "target": "two\nlines" }),
            "relation target",
        ),
        (
            json!({ "type": "about", "target": "Pricing#^7eb7bae91f7a" }),
            "read back",
        ),
    ] {
        let call = json!({
            "note": "new.md", "title": "T",
            "observations": [observation("Good"), observation("Also good")],
            "relations": [{ "type": "about", "target": "Pricing" }, bad]
        });
        let err = assert_nothing_written(&t, &writer(1), call, "invalid_line");
        assert_eq!(err.to_json()["error"]["index"], 3, "{bad}");
        assert!(
            err.to_json()["error"]["reason"]
                .as_str()
                .unwrap()
                .contains(reason),
            "{bad}: {err}"
        );
    }
    // With relations only, the first relation is index 0.
    let call =
        json!({ "note": "new.md", "title": "T", "relations": [{ "type": "BAD", "target": "X" }] });
    assert_eq!(
        assert_nothing_written(&t, &writer(1), call, "invalid_line").to_json()["error"]["index"],
        0
    );

    // What looks close to a token and is not one is text.
    let fine = json!({
        "note": "new.md", "title": "T",
        "observations": [
            obs(json!({ "text": "Issue #stated-as-open, C#, (2026 was hard), by:alex, a (note) and 50% #1" })),
            obs(json!({ "text": format!("An anchor is evidence {anchor}"), "sources": null })),
            obs(json!({ "text": "The owner said so", "sources": null, "unsourced": "standup 2026-11-30" })),
            obs(json!({ "text": "Links to [[Derived note]] and [[Pricing#^7eb7bae91f7a]] are fine" })),
            obs(json!({ "category": "tech-debt_2", "sources": [{ "title": SOURCE }, { "title": "pricing-review-2026-11-28", "at": "p.2" }, { "title": "sources/reviews/pricing-review-2026-11-28", "at": "2026-11-28" }] })),
        ]
    });
    let result = vault::append(
        &t.root,
        &writer(1),
        &request(fine),
        &ReadSet::default(),
        true,
    )
    .unwrap();
    let text = result.text.unwrap();
    assert_eq!(
        text[1],
        format!(
            "- [fact] An anchor is evidence {anchor} #stated (by:claude-code@{} 2026-11-30) (2026-11-30)",
            result.author.id
        )
    );
    assert_eq!(
        text[2],
        format!(
            "- [fact] The owner said so #stated (by:claude-code@{} 2026-11-30) (unsourced - owner fiat, standup 2026-11-30) (2026-11-30)",
            result.author.id
        )
    );
    assert!(text[4].ends_with(&format!("src:[[{SOURCE}]] src:[[pricing-review-2026-11-28]] p.2 src:[[sources/reviews/pricing-review-2026-11-28]] @2026-11-28 (2026-11-30)")));
    // Every line the server wrote reads back clean: tagged, stamped, with evidence.
    let parsed = vault::parse_note(
        "new.md",
        note_text(&t.vault(), "new.md").as_bytes(),
        &["github.com/acme/payments"],
    );
    assert_eq!(parsed.observations.len(), 5);
    for o in &parsed.observations {
        assert!(o.provenance.is_some() && o.has_evidence && o.obs_date.is_some());
        assert_eq!(
            o.stamp.as_ref().unwrap().author_id.as_deref(),
            Some(result.author.id.as_str())
        );
    }
}

/// An observation cites at most 20 sources, each once at one place, and no written line
/// is longer than 64 KiB, so one call writes a bounded number of bytes (audit P1, U-5).
/// The vault's own checks hold without the schema in front of them.
#[test]
fn an_observation_cites_each_source_once_and_a_line_is_bounded() {
    let tmp = tempfile::tempdir().unwrap();
    let t = root(&tmp.path().join("root"));
    let cites = |sources: Value| {
        json!({"note": "a.md", "title": "A", "observations": [{
            "category": "fact", "text": "x", "provenance": "stated", "sources": sources}]})
    };
    let src = |at: &str| json!({ "title": "Pricing review 2026-11-28", "at": at });
    let reason = |value: Value| match append(&t, &writer(1), value) {
        Err(Error::InvalidLine { index, reason }) => {
            assert_eq!(index, 0);
            reason
        }
        other => panic!("{other:?}"),
    };
    assert!(reason(cites(json!([src("m4"), src("m4")]))).contains("cited twice"));
    // One source note named by its title, its path and its file name is one source.
    for other in [SOURCE, "pricing-review-2026-11-28"] {
        let twice = json!([src("m4"), { "title": other, "at": "m4" }]);
        assert!(reason(cites(twice)).contains("cited twice"), "{other}");
    }
    let many: Vec<Value> = (1..=21).map(|i| src(&format!("m{i}"))).collect();
    assert!(reason(cites(json!(many))).contains("at most 20"));
    let long_at = format!("m{}", "9".repeat(70_000));
    assert!(reason(cites(json!([src(&long_at)]))).contains("at most 65536"));
    let long_type = format!("r{}", "e".repeat(70_000));
    let relation = json!({"note": "a.md", "title": "A",
        "relations": [{ "type": long_type, "target": "Pricing" }]});
    assert!(reason(relation).contains("at most 65536"));
    assert!(!t.vault().vault_dir().join("a.md").exists());
    // Two places of one source, and twenty sources, are written.
    let twenty: Vec<Value> = (1..=20).map(|i| src(&format!("m{i}"))).collect();
    let result = append(&t, &writer(1), cites(json!(twenty))).unwrap();
    assert_eq!(result.written.len(), 1);
    assert_eq!(note_text(&t.vault(), "a.md").matches("src:[[").count(), 20);
}

#[test]
fn a_source_is_preferred_over_a_derived_note_of_the_same_title() {
    let tmp = tempfile::tempdir().unwrap();
    let t = root(&tmp.path().join("root"));
    // A summary titled like the transcript it summarises, earlier in path order.
    t.write_note(
        "notes/pricing-review.md",
        "---\ntitle: Pricing review 2026-11-28\n---\nA summary.\n",
    );
    let result = append(
        &t,
        &writer(1),
        json!({
            "note": "a.md", "title": "A", "observations": [observation("Cites the transcript")]
        }),
    )
    .unwrap();
    let lease = t.lease();
    sync_vault(&t.root, &lease).unwrap();
    let catalog = Catalog::open_ro(&t.root).unwrap();
    let to: String = catalog
        .conn
        .query_row(
            "SELECT t.path FROM rel r JOIN note t ON t.id = r.to_note WHERE r.type = 'src'",
            [],
            |r| r.get(0),
        )
        .unwrap();
    assert_eq!(to, SOURCE);
    assert_eq!(result.written.len(), 1);
}

// ---------------------------------------------------------------------------
// Authors
// ---------------------------------------------------------------------------

#[test]
fn an_author_record_is_written_once_per_author() {
    let tmp = tempfile::tempdir().unwrap();
    let t = root(&tmp.path().join("root"));
    let call = |note: &str, model: Option<&str>| {
        // A title of its own for each note: a second note may not take a title that
        // already names another.
        let mut c = json!({ "note": note, "title": format!("T of {note}"),
                            "observations": [observation("One")] });
        if let Some(model) = model {
            c["model"] = json!(model);
        }
        c
    };
    let first = append(
        &t,
        &writer(1),
        call("a.md", Some("anthropic/claude-fable-5-2")),
    )
    .unwrap();
    let record = t
        .vault()
        .authors_dir()
        .join(format!("{}.md", first.author.id));
    let written = std::fs::read(&record).unwrap();
    // The same author a month later: the record is not touched, date included.
    let later = Writer {
        seq: 2,
        today: date("2026-12-31"),
        now: time("2026-12-31T10:00:00Z"),
        ..writer(2)
    };
    let second = append(&t, &later, call("b.md", Some("anthropic/claude-fable-5-2"))).unwrap();
    assert_eq!(second.author, first.author);
    assert_eq!(std::fs::read(&record).unwrap(), written);
    assert!(
        note_text(&t.vault(), "b.md")
            .contains(&format!("(by:claude-code@{} 2026-12-31)", first.author.id))
    );

    // Another model, another harness, or none at all: each a new author.
    let other_model = append(
        &t,
        &writer(3),
        call("c.md", Some("anthropic/claude-fable-6")),
    )
    .unwrap();
    let other_harness = append(
        &t,
        &Writer {
            client: Some("claude-code 3.0"),
            ..writer(4)
        },
        call("d.md", Some("anthropic/claude-fable-5-2")),
    )
    .unwrap();
    let no_model = append(&t, &writer(5), call("e.md", None)).unwrap();
    let no_client = append(
        &t,
        &Writer {
            client: None,
            ..writer(6)
        },
        call("f.md", None),
    )
    .unwrap();
    assert_eq!(
        (no_model.author.model.clone(), no_model.author.model_trust),
        (None, None)
    );
    assert_eq!(
        (
            no_client.author.harness.clone(),
            no_client.author.harness_trust
        ),
        (None, None)
    );
    // Pinned in the config: `configured`, whatever the client says. The kind is the
    // one its table gives; `mixed` is not a kind of an agent (contract 7.1).
    let pinned = append(
        &t,
        &Writer {
            caller: as_agent(Some("pinned")),
            ..writer(7)
        },
        call("g.md", Some("anthropic/claude-fable-5-2")),
    )
    .unwrap();
    assert_eq!(pinned.author.kind, AuthorKind::Ai);
    assert_eq!(pinned.author.model.as_deref(), Some("example/pinned-1"));
    assert_eq!(
        (pinned.author.model_trust, pinned.author.harness_trust),
        (Some(Trust::Configured), Some(Trust::Configured))
    );
    assert_eq!(pinned.author.harness.as_deref(), Some("house"));
    // The owner, writing through a tool with no client name.
    let human = append(&t, &Writer { caller: as_agent(Some("alex")), client: None, ..writer(8) }, json!({
        "note": "h.md", "title": "H",
        "observations": [{ "category": "rule", "text": "No deploys on Friday", "provenance": "stated", "unsourced": "standup 2026-11-30" }]
    }))
    .unwrap();
    assert_eq!(human.author.id, "21087dc5");
    assert_eq!(
        note_text(&t.vault(), "h.md").lines().last().unwrap(),
        "- [rule] No deploys on Friday #stated (by:alex@21087dc5 2026-11-30) (unsourced - owner fiat, standup 2026-11-30) (2026-11-30)"
    );

    let ids: std::collections::BTreeSet<String> = [
        &first,
        &other_model,
        &other_harness,
        &no_model,
        &no_client,
        &pinned,
        &human,
    ]
    .iter()
    .map(|r| r.author.id.clone())
    .collect();
    assert_eq!(ids.len(), 7);
    let records: Vec<String> = files_under(&t.vault().authors_dir()).into_keys().collect();
    assert_eq!(
        records,
        ids.iter().map(|id| format!("{id}.md")).collect::<Vec<_>>()
    );

    // Every record validates, and the index holds each as a record.
    let lease = t.lease();
    sync_vault(&t.root, &lease).unwrap();
    let catalog = Catalog::open_ro(&t.root).unwrap();
    assert_eq!(
        vault::index_report(&catalog.conn).unwrap().rejected_authors,
        0
    );
    let n: i64 = catalog
        .conn
        .query_row(
            "SELECT count(*) FROM author WHERE origin = 'record'",
            [],
            |r| r.get(0),
        )
        .unwrap();
    assert_eq!(n, 7);
    let n: i64 = catalog
        .conn
        .query_row("SELECT count(*) FROM \"write\"", [], |r| r.get(0))
        .unwrap();
    assert_eq!(n, 8);

    // A record that was tampered with is never replaced, and its author cannot write.
    std::fs::write(
        &record,
        String::from_utf8(written)
            .unwrap()
            .replace("kind: ai", "kind: human"),
    )
    .unwrap();
    let before = files_under(&t.vault().vault_dir());
    let err = append(
        &t,
        &writer(9),
        call("z.md", Some("anthropic/claude-fable-5-2")),
    )
    .unwrap_err();
    assert_eq!(err.code(), "internal");
    assert!(err.to_string().contains("never rewritten"), "{err}");
    assert_eq!(files_under(&t.vault().vault_dir()), before);
}

// ---------------------------------------------------------------------------
// The index after a write
// ---------------------------------------------------------------------------

#[test]
fn the_holder_of_the_lease_indexes_after_a_write_and_a_reader_reads_the_file() {
    let tmp = tempfile::tempdir().unwrap();
    let t = root(&tmp.path().join("root"));
    let lease = t.lease();
    sync_vault(&t.root, &lease).unwrap();
    let call = request(json!({
        "note": "projects/pricing.md", "title": "Pricing", "model": "anthropic/claude-fable-5-2",
        "observations": [observation("Lookups use the zebra client")]
    }));
    let find = |text: &str| {
        let catalog = Catalog::open_ro(&t.root).unwrap();
        let query = NoteQuery {
            pattern: Pattern {
                query: text.into(),
                mode: SearchMode::Words,
                case_sensitive: false,
            },
            ..NoteQuery::default()
        };
        vault::search(&catalog.conn, &t.root, &query).unwrap().len()
    };

    // A reader: the write lands, the catalog does not know it, and `read` serves the
    // file with the checksum the next append needs.
    let first =
        vault::append_and_index(&t.root, None, &writer(1), &call, &ReadSet::default(), false)
            .unwrap();
    assert_eq!(find("zebra"), 0);
    let catalog = Catalog::open_ro(&t.root).unwrap();
    let read = vault::read(
        &catalog.conn,
        &t.root,
        "projects/pricing.md",
        None,
        400,
        true,
    )
    .unwrap();
    let Loc::Note(loc) = &read.loc else { panic!() };
    assert_eq!(loc.checksum, first.checksum);
    let lines = read.lines.unwrap();
    assert_eq!(lines.len(), 1);
    assert_eq!(
        lines[0].author, first.author,
        "read from the record file, which the catalog has not seen"
    );
    assert_eq!(
        lines[0].loc.line_id.as_deref(),
        Some(first.written[0].line_id.as_str())
    );
    drop(catalog);

    // The indexer: the catalog shows the lines as soon as the call returns.
    let next = request(json!({
        "note": "projects/pricing.md", "expected_checksum": loc.checksum,
        "model": "anthropic/claude-fable-5-2",
        "observations": [observation("Quotes use the okapi cache")]
    }));
    let second = vault::append_and_index(
        &t.root,
        Some(&lease),
        &writer(2),
        &next,
        &ReadSet::default(),
        false,
    )
    .unwrap();
    assert_eq!(find("zebra"), 1);
    assert_eq!(find("okapi"), 1);
    let catalog = Catalog::open_ro(&t.root).unwrap();
    let write_ids: Vec<String> = catalog
        .conn
        .prepare("SELECT write_id FROM obs ORDER BY line")
        .unwrap()
        .query_map([], |r| r.get(0))
        .unwrap()
        .collect::<Result<_, _>>()
        .unwrap();
    assert_eq!(write_ids, [first.write_id, second.write_id]);
    assert_eq!(
        exograph::store::vault_stats(&catalog.conn).unwrap().lines,
        2
    );
}

/// The log line is written first, then the note. When the note cannot be written the
/// call fails, the log keeps its line, and the indexer ignores it.
#[cfg(unix)]
#[test]
fn a_write_whose_note_never_landed_is_an_abandoned_log_line() {
    use std::os::unix::fs::PermissionsExt;
    let tmp = tempfile::tempdir().unwrap();
    let t = root(&tmp.path().join("root"));
    let dir = t.vault().vault_dir().join("locked");
    std::fs::create_dir_all(&dir).unwrap();
    std::fs::set_permissions(&dir, std::fs::Permissions::from_mode(0o555)).unwrap();
    let call = json!({ "note": "locked/a.md", "title": "A", "model": "anthropic/claude-fable-5-2", "observations": [observation("Never lands")] });
    let err = append(&t, &writer(1), call.clone()).unwrap_err();
    std::fs::set_permissions(&dir, std::fs::Permissions::from_mode(0o755)).unwrap();
    assert_eq!(err.code(), "internal", "{err}");
    assert!(!dir.join("a.md").exists());
    assert_eq!(
        files_under(&dir).len(),
        0,
        "no temporary file is left behind"
    );
    assert_eq!(
        log_lines(&t.vault()).len(),
        1,
        "the log line was written first"
    );

    let lease = t.lease();
    sync_vault(&t.root, &lease).unwrap();
    let catalog = Catalog::open_ro(&t.root).unwrap();
    assert_eq!(
        vault::index_report(&catalog.conn).unwrap().ignored_writes,
        1
    );
    let n: i64 = catalog
        .conn
        .query_row("SELECT count(*) FROM \"write\"", [], |r| r.get(0))
        .unwrap();
    assert_eq!(n, 0);
    drop(catalog);

    // The retry is a new write, and the only one the index knows, although both
    // entries name the same line and that line is in the note now: the retry found the
    // note in the state the first entry expected, so the first never landed.
    let retry = append(&t, &writer(2), call).unwrap();
    assert_eq!(log_lines(&t.vault()).len(), 2);
    sync_vault(&t.root, &lease).unwrap();
    let catalog = Catalog::open_ro(&t.root).unwrap();
    let ids: Vec<String> = catalog
        .conn
        .prepare("SELECT id FROM \"write\"")
        .unwrap()
        .query_map([], |r| r.get(0))
        .unwrap()
        .collect::<Result<_, _>>()
        .unwrap();
    assert_eq!(ids, std::slice::from_ref(&retry.write_id));
    let credited: Vec<Option<String>> = catalog
        .conn
        .prepare("SELECT write_id FROM obs")
        .unwrap()
        .query_map([], |r| r.get(0))
        .unwrap()
        .collect::<Result<_, _>>()
        .unwrap();
    assert_eq!(credited, [Some(retry.write_id)]);
    assert_eq!(
        vault::index_report(&catalog.conn).unwrap().ignored_writes,
        1
    );
}

// ---------------------------------------------------------------------------
// Concurrent writers
// ---------------------------------------------------------------------------

/// Of several writers that present the same checksum, exactly one succeeds; the rest
/// are told the note changed, and nothing of theirs is in the note or in the log.
#[test]
fn of_concurrent_writers_with_one_checksum_exactly_one_succeeds() {
    let tmp = tempfile::tempdir().unwrap();
    let t = root(&tmp.path().join("root"));
    let created = append(
        &t,
        &writer(1),
        json!({ "note": "race.md", "title": "Race", "observations": [observation("Start")] }),
    )
    .unwrap();
    for round in 0..5 {
        let expected = checksum_of(&t.vault(), "race.md");
        let before = note_text(&t.vault(), "race.md");
        let writers = 8;
        let barrier = std::sync::Barrier::new(writers);
        let results: Vec<Result<AppendResult, Error>> = std::thread::scope(|scope| {
            let handles: Vec<_> = (0..writers)
                .map(|i| {
                    let (root, barrier, expected) = (&t.root, &barrier, expected.clone());
                    scope.spawn(move || {
                        let session =
                            format!("{:012x}", 0xabc0_0000_0000u64 + (round * 100 + i) as u64);
                        let w = Writer {
                            session: &session,
                            seq: 1,
                            ..writer(1)
                        };
                        let call = request(json!({
                            "note": "race.md", "expected_checksum": expected,
                            "observations": [observation(&format!("Round {round} writer {i}"))]
                        }));
                        barrier.wait();
                        vault::append(root, &w, &call, &ReadSet::default(), false)
                    })
                })
                .collect();
            handles.into_iter().map(|h| h.join().unwrap()).collect()
        });
        let won: Vec<&AppendResult> = results.iter().filter_map(|r| r.as_ref().ok()).collect();
        assert_eq!(won.len(), 1, "round {round}: {results:#?}");
        let after = note_text(&t.vault(), "race.md");
        assert_eq!(won[0].checksum, note_checksum(after.as_bytes()));
        for lost in results.iter().filter_map(|r| r.as_ref().err()) {
            let Error::StaleChecksum { checksum, .. } = lost else {
                panic!("round {round}: a loser failed with {lost}");
            };
            assert_eq!(
                *checksum, won[0].checksum,
                "the loser is told the winner's checksum"
            );
        }
        // The note grew by exactly the winner's line, and is whole.
        assert_eq!(after.lines().count(), before.lines().count() + 1);
        assert!(after.starts_with(before.trim_end_matches('\n')));
        assert_eq!(after.matches(&format!("Round {round} writer")).count(), 1);
    }
    assert_ne!(checksum_of(&t.vault(), "race.md"), created.checksum);
    // One log line per successful write, and none for a refused one.
    let log = log_lines(&t.vault());
    assert_eq!(log.len(), 6);
    // No two writes found the same note: each entry's `before` is the `after` of
    // another, back to the write that created the note, and no `after` is there twice.
    let afters: std::collections::BTreeSet<&str> =
        log.iter().map(|e| e["after"].as_str().unwrap()).collect();
    assert_eq!(afters.len(), 6);
    for entry in &log {
        assert!(
            entry["before"].is_null() || afters.contains(entry["before"].as_str().unwrap()),
            "{entry}"
        );
    }
    // No temporary file is left in the vault.
    assert!(
        files_under(&t.vault().vault_dir())
            .keys()
            .all(|p| !p.ends_with(".tmp"))
    );
}

/// Writers that read the checksum again and retry all get their lines in: no write is
/// lost, and no line is written twice.
#[test]
fn writers_that_retry_lose_nothing() {
    let tmp = tempfile::tempdir().unwrap();
    let t = root(&tmp.path().join("root"));
    append(
        &t,
        &writer(1),
        json!({ "note": "busy.md", "title": "Busy", "observations": [observation("Start")] }),
    )
    .unwrap();
    let (writers, each) = (6, 8);
    let vault = t.vault();
    std::thread::scope(|scope| {
        for i in 0..writers {
            let (root, vault) = (&t.root, &vault);
            scope.spawn(move || {
                let session = format!("{:012x}", 0xdef0_0000_0000u64 + i as u64);
                for n in 0..each {
                    let mut attempts = 0;
                    loop {
                        attempts += 1;
                        assert!(attempts < 500, "writer {i} starved");
                        let w = Writer {
                            session: &session,
                            seq: n as u32 + 1,
                            ..writer(1)
                        };
                        let call = request(json!({
                            "note": "busy.md", "expected_checksum": checksum_of(vault, "busy.md"),
                            "observations": [observation(&format!("Writer {i} line {n}"))]
                        }));
                        match vault::append(root, &w, &call, &ReadSet::default(), false) {
                            Ok(_) => break,
                            Err(Error::StaleChecksum { .. }) => continue,
                            Err(other) => panic!("writer {i}: {other}"),
                        }
                    }
                }
            });
        }
    });
    let text = note_text(&t.vault(), "busy.md");
    for i in 0..writers {
        for n in 0..each {
            assert_eq!(
                text.matches(&format!("Writer {i} line {n} #stated"))
                    .count(),
                1,
                "writer {i} line {n}"
            );
        }
    }
    assert_eq!(
        text.lines().filter(|l| l.starts_with("- [fact]")).count(),
        1 + writers * each
    );
    assert_eq!(log_lines(&t.vault()).len(), 1 + writers * each);
    // Every write is in the index, each with its own line.
    let lease = t.lease();
    let stats = sync_vault(&t.root, &lease).unwrap();
    assert_eq!(stats.lines as usize, 1 + writers * each);
    let catalog = Catalog::open_ro(&t.root).unwrap();
    assert_eq!(
        vault::index_report(&catalog.conn).unwrap().ignored_writes,
        0
    );
    let n: i64 = catalog
        .conn
        .query_row("SELECT count(DISTINCT write_id) FROM obs", [], |r| r.get(0))
        .unwrap();
    assert_eq!(n as usize, 1 + writers * each);
}

#[test]
fn of_concurrent_creators_of_one_note_exactly_one_succeeds() {
    let tmp = tempfile::tempdir().unwrap();
    let t = root(&tmp.path().join("root"));
    let writers = 8;
    let barrier = std::sync::Barrier::new(writers);
    let results: Vec<Result<AppendResult, Error>> = std::thread::scope(|scope| {
        let handles: Vec<_> = (0..writers)
            .map(|i| {
                let (root, barrier) = (&t.root, &barrier);
                scope.spawn(move || {
                    let session = format!("{:012x}", 0x1230_0000_0000u64 + i as u64);
                    let w = Writer {
                        session: &session,
                        seq: 1,
                        ..writer(1)
                    };
                    let call = request(json!({
                        "note": "fresh/new.md", "title": format!("Created by {i}"),
                        "observations": [observation(&format!("Creator {i}"))]
                    }));
                    barrier.wait();
                    vault::append(root, &w, &call, &ReadSet::default(), false)
                })
            })
            .collect();
        handles.into_iter().map(|h| h.join().unwrap()).collect()
    });
    assert_eq!(
        results.iter().filter(|r| r.is_ok()).count(),
        1,
        "{results:#?}"
    );
    // The rest find a note where they meant to create one, and are told that a title
    // is only for a note that does not exist.
    for lost in results.iter().filter_map(|r| r.as_ref().err()) {
        assert_eq!(lost.code(), "invalid_argument", "{lost}");
        assert_eq!(lost.to_json()["error"]["field"], "title", "{lost}");
    }
    let text = note_text(&t.vault(), "fresh/new.md");
    assert_eq!(text.matches("Creator ").count(), 1);
    assert_eq!(text.matches("title: Created by").count(), 1);
    assert_eq!(log_lines(&t.vault()).len(), 1);
}

/// The same race between processes. The test binary starts itself several times; each
/// child runs [`child_writer`] alone and reports on its standard output.
#[test]
fn of_concurrent_processes_with_one_checksum_exactly_one_succeeds() {
    let tmp = tempfile::tempdir().unwrap();
    let t = root(&tmp.path().join("root"));
    append(
        &t,
        &writer(1),
        json!({ "note": "race.md", "title": "Race", "observations": [observation("Start")] }),
    )
    .unwrap();
    let expected = checksum_of(&t.vault(), "race.md");
    let go = tmp.path().join("go");
    let children: Vec<std::process::Child> = (0..4)
        .map(|i| {
            std::process::Command::new(std::env::current_exe().unwrap())
                .args(["--exact", "child_writer", "--nocapture", "--test-threads=1"])
                .env("EXOGRAPH_TEST_CHILD_ROOT", t.root.dir())
                .env("EXOGRAPH_TEST_CHILD_CHECKSUM", &expected)
                .env("EXOGRAPH_TEST_CHILD_GO", &go)
                .env("EXOGRAPH_TEST_CHILD_ID", i.to_string())
                .stdout(std::process::Stdio::piped())
                .stderr(std::process::Stdio::piped())
                .spawn()
                .unwrap()
        })
        .collect();
    // Let every child reach its starting line, then start them together.
    std::thread::sleep(std::time::Duration::from_millis(300));
    std::fs::write(&go, "go").unwrap();
    let outcomes: Vec<String> = children
        .into_iter()
        .map(|child| {
            let output = child.wait_with_output().unwrap();
            let stdout = String::from_utf8_lossy(&output.stdout).into_owned();
            assert!(
                output.status.success(),
                "{stdout}\n{}",
                String::from_utf8_lossy(&output.stderr)
            );
            stdout
                .lines()
                .find_map(|l| l.split_once("CHILD-RESULT ").map(|(_, r)| r.to_string()))
                .unwrap_or_else(|| panic!("a child reported nothing: {stdout}"))
        })
        .collect();
    let won: Vec<&String> = outcomes.iter().filter(|o| o.starts_with("ok ")).collect();
    assert_eq!(won.len(), 1, "{outcomes:?}");
    let now = checksum_of(&t.vault(), "race.md");
    assert_eq!(*won[0], format!("ok {now}"));
    assert_eq!(
        outcomes
            .iter()
            .filter(|o| **o == format!("stale {now}"))
            .count(),
        3,
        "{outcomes:?}"
    );
    assert_eq!(
        note_text(&t.vault(), "race.md").matches("Process ").count(),
        1
    );
    assert_eq!(log_lines(&t.vault()).len(), 2);
}

/// Not a test of its own: the body of a child process of the test above. Without the
/// environment that test sets, it does nothing.
#[test]
fn child_writer() {
    let Some(root_dir) = std::env::var_os("EXOGRAPH_TEST_CHILD_ROOT") else {
        return;
    };
    let expected = std::env::var("EXOGRAPH_TEST_CHILD_CHECKSUM").unwrap();
    let id: u64 = std::env::var("EXOGRAPH_TEST_CHILD_ID")
        .unwrap()
        .parse()
        .unwrap();
    let go = std::path::PathBuf::from(std::env::var_os("EXOGRAPH_TEST_CHILD_GO").unwrap());
    let root = Root::open(root_dir).unwrap();
    let session = format!("{:012x}", 0xc0de_0000_0000u64 + id);
    let w = Writer {
        session: &session,
        seq: 1,
        ..writer(1)
    };
    let call = request(json!({
        "note": "race.md", "expected_checksum": expected,
        "observations": [observation(&format!("Process {id}"))]
    }));
    for _ in 0..20_000 {
        if go.exists() {
            break;
        }
        std::thread::sleep(std::time::Duration::from_millis(1));
    }
    match vault::append(&root, &w, &call, &ReadSet::default(), false) {
        Ok(result) => println!("CHILD-RESULT ok {}", result.checksum),
        Err(Error::StaleChecksum { checksum, .. }) => println!("CHILD-RESULT stale {checksum}"),
        Err(other) => println!("CHILD-RESULT error {other}"),
    }
}

/// On a file system that ignores case a note has one path all the same: the one the
/// vault spells. A write under another spelling is turned away, and a read answers
/// with the vault's spelling.
#[test]
fn a_note_has_one_spelling_on_a_file_system_that_ignores_case() {
    let tmp = tempfile::tempdir().unwrap();
    let t = root(&tmp.path().join("root"));
    t.write_note("Projects/Pricing.md", "# Pricing\n");
    if !t.vault().vault_dir().join("projects/pricing.md").exists() {
        // This file system tells the two apart, so they are two notes.
        return;
    }
    let checksum = checksum_of(&t.vault(), "Projects/Pricing.md");
    for note in [
        "projects/pricing.md",
        "Projects/pricing.md",
        "projects/Pricing.md",
    ] {
        let call = json!({ "note": note, "expected_checksum": checksum, "observations": [observation("One")] });
        let err = assert_nothing_written(&t, &writer(1), call, "invalid_argument");
        assert_eq!(err.to_json()["error"]["field"], "note");
        assert!(err.to_string().contains("Projects"), "{err}");
        // Nor is a new note created beside it under another spelling of the directory.
        let call = json!({ "note": "projects/other.md", "title": "Other", "observations": [observation("One")] });
        assert_nothing_written(&t, &writer(1), call, "invalid_argument");
    }
    let lease = t.lease();
    sync_vault(&t.root, &lease).unwrap();
    let catalog = Catalog::open_ro(&t.root).unwrap();
    let read = vault::read(
        &catalog.conn,
        &t.root,
        "projects/pricing.md",
        None,
        10,
        false,
    )
    .unwrap();
    let Loc::Note(loc) = read.loc else { panic!() };
    assert_eq!(loc.note, "Projects/Pricing.md");
    append(&t, &writer(1), json!({ "note": loc.note, "expected_checksum": loc.checksum, "observations": [observation("One")] })).unwrap();
}
