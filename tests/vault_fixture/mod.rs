//! The fixture vault under `fixtures/vault/`: invented content in the format of
//! contract sections 4 and 5, and the code that writes it.
//!
//! Half of the fixture is the vault "as it is written today": sources, and notes written
//! by hand or by an assistant before stamps carried author ids. The other half is
//! written here through `vault::append`, so its stamps, author records, write log,
//! checksums and line ids are exactly what the server produces. A test compares the
//! committed directory with what this code writes; after a deliberate change to the
//! canonical form, regenerate it with
//! `EXOGRAPH_WRITE_FIXTURE=1 cargo test --test vault the_committed_fixture`.

#![expect(dead_code, reason = "each test crate uses only part of it")]

use std::collections::BTreeMap;
use std::path::{Path, PathBuf};

use exograph::access::Caller;
use exograph::mcp::types::{AppendResult, NoteRead, ReadSet};
use exograph::store::Root;
use exograph::store::testkit::{self, TestRoot};
use exograph::util::{NoteDate, line_id, note_checksum, parse_rfc3339};
use exograph::vault::{self, AppendRequest, Writer};
use serde_json::{Value, json};

/// The fictional repository the fixture's anchors point into. It is configured and
/// never fetched, so every anchor into it is `unresolved`.
pub const PAYMENTS: &str = "example.test/acme/payments";
/// The commit the fixture's anchors pin. It exists nowhere.
pub const COMMIT: &str = "3c9d0e1f2a3b4c5d6e7f8a9b0c1d2e3f4a5b6c7d";

/// The `exograph.toml` the fixture vault was written under: an organisation of one
/// person, `alex`, who owns both agents. `[legacy]` gives the kind of the names that
/// stamps without an id carry (contract 5.1).
pub const CONFIG: &str = r#"schema       = 2
organisation = "alex"

[[repo]]
url = "https://example.test/acme/payments.git"
id  = "example.test/acme/payments"

[people.alex]

[agents.claude-code]
kind  = "ai"
owner = "person:alex"

[agents.research-bot]
kind    = "ai"
owner   = "person:alex"
model   = "example/research-1"
harness = "research-harness"

[legacy]
claude = "ai"
alex   = "human"
"#;

/// The vault the fixture is: the private vault of `alex`, where a write by `alex` or by
/// an agent acting for `alex` goes when it names no vault (contract 7.3).
pub const VAULT: &str = "person/alex";

pub fn fixture_dir() -> PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR")).join("fixtures/vault")
}

/// The caller a test names with one word on `root`, as the start-up flags give it
/// ([`testkit::caller`]): `alex` is `--as person:alex`, and any other name is that agent
/// acting for alex, `--as agent:<name> --for person:alex`. `None` for no name, or a
/// name that gives no caller. Leaked, so that a `Writer` built from it can be `'static`.
pub fn caller(root: &Root, who: Option<&str>) -> Option<&'static Caller> {
    let caller = testkit::caller(root, who)?;
    Some(Box::leak(Box::new(caller)))
}

pub fn time(s: &str) -> i64 {
    parse_rfc3339(s).unwrap()
}

pub fn date(s: &str) -> NoteDate {
    NoteDate::parse(s).unwrap()
}

/// Every file under `dir`, by its `/`-separated path relative to it.
pub fn files_under(dir: &Path) -> BTreeMap<String, Vec<u8>> {
    fn walk(dir: &Path, base: &Path, out: &mut BTreeMap<String, Vec<u8>>) {
        let Ok(entries) = std::fs::read_dir(dir) else {
            return;
        };
        for entry in entries {
            let path = entry.unwrap().path();
            if path.is_dir() {
                walk(&path, base, out);
            } else {
                let rel = path
                    .strip_prefix(base)
                    .unwrap()
                    .to_string_lossy()
                    .replace('\\', "/");
                out.insert(rel, std::fs::read(&path).unwrap());
            }
        }
    }
    let mut out = BTreeMap::new();
    walk(dir, dir, &mut out);
    out
}

pub fn copy_dir(from: &Path, to: &Path) {
    for (rel, bytes) in files_under(from) {
        let path = to.join(&rel);
        std::fs::create_dir_all(path.parent().unwrap()).unwrap();
        std::fs::write(path, bytes).unwrap();
    }
}

/// A root under [`CONFIG`] with nothing in its vault, [`VAULT`]: `t.vault()` is the
/// root narrowed to it, and `t.write_note` writes there.
pub fn empty_root(dir: &Path) -> TestRoot {
    TestRoot::with_config(dir, CONFIG).in_vault(VAULT)
}

/// A root whose vault ([`VAULT`]) is a copy of the committed fixture.
pub fn fixture_root(dir: &Path) -> TestRoot {
    let t = empty_root(dir);
    copy_dir(&fixture_dir(), &t.vault().vault_dir());
    t
}

// ---------------------------------------------------------------------------
// The part written by hand
// ---------------------------------------------------------------------------

const SYNC: &str = "---
title: Payments sync 2026-09-14
type: meeting
attendees: [Alex Moreau, Sam Field, Priya Nair]
---
# Payments sync 2026-09-14

m1 Alex: the refund window stays at 30 days until the ledger migration is done.
m2 Sam: retries on card declines are capped at three, with backoff.
m3 Priya: the settlement job still reads the legacy ledger table.
m4 Alex: after the migration, refunds are computed from ledger entries, not from orders.
m5 Sam: the idempotency key is the order id plus the attempt number.
m6 Priya: we should not ship the migration in the last week of the quarter.
";

const PRICING_REVIEW: &str = "---
title: \"Pricing review 2026-11-28\"
type: meeting
---
# Pricing review 2026-11-28

m1 Alex: every price lookup goes through the pricing client.
m2 Priya: quotes were served from the legacy cache from June 10 until July 27.
m3 Sam: the cache was switched off on July 27.
m4 Alex: the refund window becomes 45 days on January 1.
";

const HANDBOOK: &str = "---
title: Refund policy handbook
type: document
---
# Refund policy handbook

p.3 Refunds are issued to the original payment method.
p.7 A refund request older than the refund window is declined automatically.
p.12 Partial refunds are allowed once per order.
";

const LEDGER_THREAD: &str = "# Ledger thread 2026-10-02

m1 Priya: the dual-write to the new ledger is on for card payments.
m2 Sam: bank transfers are not dual-written yet.
m3 Priya: the backfill covers entries since 2025-01-01.

- [note] a line in a source is text, not an observation #stated
- depends_on [[Payments Platform]]
";

const SAM: &str = "---
title: Sam Field
type: person
author: claude
tags:
  - people
  - payments
---
# Sam Field

Engineer on the payments team. Works with [[Priya Nair]].

## Observations

- [role] Owns the retry logic for card declines #stated (by:claude 2026-09-15) src:[[Payments sync 2026-09-14]] @m2 (2026-09-14)
- [preference] Prefers design notes before code review #hunch (2026-09)
- [fact] Wrote the idempotency key scheme #inferred src:[[Payments sync 2026-09-14]] @m5
- [ ] ask Sam about the bank transfer path
- [x] introduce Sam to the ledger thread

## Relations

- works_on [[Payments Platform]]
- works_with [[Priya Nair]]
";

const PRIYA: &str = "# Priya Nair

- [role] Runs the ledger migration
- [fact] Asked not to ship in the last week of a quarter #stated (by:alex 2026-09-14) src:[[Payments sync 2026-09-14]] @m6 (2026-09-14)
- [contact] Usually reachable in the payments channel (unsourced - owner fiat, hallway 2026-09)

- works_on [[Ledger Migration]]
- reports_to [[Alex Moreau]]
";

fn platform() -> String {
    format!(
        "---
title: \"Payments
  Platform\"
type: 'project'
author: claude
tags: [payments, \"core systems\"]
aliases:
  - Payments
status: active
---
# Payments Platform

The service that charges, refunds and settles. See [[Ledger Migration]] and the
[[Refund policy handbook|handbook]].

## Observations

- [fact] Refunds go through code://{PAYMENTS}/src/refund.rs#RefundService.issue@{COMMIT} #inferred (by:claude 2026-09-15) src:[[Payments sync 2026-09-14]] @m4 (2026-09-14)
- [fact] Retries are capped in code://{PAYMENTS}/src/retry.rs#L12-L40@{COMMIT} #stated (by:claude 2026-09-15) src:[[Payments sync 2026-09-14]] @m2 (2026-09-14)
- [fact] The settlement job is configured in code://{PAYMENTS}/config/settlement%20jobs.toml@{COMMIT} #stated (by:claude 2026-09-15) (unsourced - owner fiat, walkthrough 2026-09-15) (2026-09-15)
- [note] The whole service was read at code://{PAYMENTS}@{COMMIT} (by:claude 2026-09-15)
- [status] @effective[2026-06-10,2026-07-27) Quotes were served from the legacy cache #stated (by:claude 2026-11-29) src:[[Pricing review 2026-11-28]] @m2 (2026-07-27)
- [status] @effective:2026-07-27 The legacy cache is off #stated (by:claude 2026-11-29) src:[[Pricing review 2026-11-28]] @2026-11-28 (2026-11-28)
- [rule] Refunds return to the original payment method #stated (by:alex 2026-10-01) src:[[Refund policy handbook]] p.3 (2026-10-01)
- [rule] No deploys in the last week of a quarter #stated (by:alex 2026-09-14) (unsourced - owner fiat, payments sync 2026-09-14) (2026-09-14)
- [idea] The fraud service may share the retry code code://example.test/acme/fraud/src/retry.rs@0123456789abcdef0123456789abcdef01234567 #hunch (by:claude 2026-10-02) (2026-10-02)
- [fact] An older reading pinned a short commit code://{PAYMENTS}/README.md@3c9d0e1 #inferred (by:claude 2026-09-15) (2026-09-15)

```rust
// - [fact] A line inside a fenced block is not an observation #stated
fn issue() {{}}
- [fact] Nor is this one #stated (2026-01-01)
```

## Relations

- depends_on [[Ledger Migration]]
- documented_in [[Refund policy handbook]]
- owned_by [[Sam Field]]
"
    )
}

/// The first decision of the retry policy note, which a later line of it supersedes.
pub const RETRY_OLD: &str = "- [decision] Card declines are retried five times #stated (by:alex 2026-03-02) (unsourced - owner fiat, planning 2026-03-02) (2026-03-02)";

fn retry_policy() -> String {
    format!(
        "---
title: Retry policy
type: decision
author: alex
---
# Retry policy

## Observations

{RETRY_OLD}
- [superseded] Retries are capped at three, replacing [[Retry policy#^{}]] #stated (by:alex 2026-09-14) src:[[Payments sync 2026-09-14]] @m2 (2026-09-14)

## Relations

- applies_to [[Payments Platform]]
",
        line_id(RETRY_OLD)
    )
}

/// An author record whose id does not match its fields: the indexer rejects it.
const TAMPERED_RECORD: &str = "---
type: author
id: deadbeef
kind: human
principal: alex
agent: claude-code
created: 2026-10-10
---
";

// ---------------------------------------------------------------------------
// The part written through note_append
// ---------------------------------------------------------------------------

fn request(value: Value) -> AppendRequest {
    serde_json::from_value(value).unwrap()
}

fn read_notes(root: &Root, paths: &[&str]) -> Vec<NoteRead> {
    paths
        .iter()
        .map(|path| NoteRead {
            vault: String::new(),
            path: path.to_string(),
            checksum: note_checksum(&std::fs::read(root.vault_dir().join(path)).unwrap()),
        })
        .collect()
}

fn tools(counts: &[(&str, u64)]) -> BTreeMap<String, u64> {
    counts.iter().map(|(t, n)| (t.to_string(), *n)).collect()
}

/// What the five writes of the fixture returned, for the tests that look for them.
pub struct Written {
    /// Creates `decisions/refund-window.md`: claude-code, having read two sources.
    pub window: AppendResult,
    /// Creates `projects/ledger-migration.md`: research-bot, having read the note above.
    pub migration: AppendResult,
    /// Creates `projects/q1-plan.md`: claude-code under a newer harness, having read the
    /// migration note. With the two above: a chain three hops deep.
    pub plan: AppendResult,
    /// Appends a superseding line to `decisions/refund-window.md`.
    pub supersede: AppendResult,
    /// Creates `reviews/2026-12-review.md`: the owner's endorsements and a contradiction.
    pub review: AppendResult,
}

/// Writes the whole fixture vault into the vault directory of `root`, which must have
/// been opened with [`CONFIG`] and narrowed to [`VAULT`] (`TestRoot::vault`).
pub fn write_fixture(root: &Root) -> Written {
    let vault = root.vault_dir();
    let write = |rel: &str, content: &str| {
        let path = vault.join(rel);
        std::fs::create_dir_all(path.parent().unwrap()).unwrap();
        std::fs::write(path, content).unwrap();
    };
    write("sources/meetings/payments-sync-2026-09-14.md", SYNC);
    write(
        "sources/meetings/pricing-review-2026-11-28.md",
        PRICING_REVIEW,
    );
    write("sources/docs/refund-policy.md", HANDBOOK);
    write("sources/chats/ledger-thread-2026-10-02.md", LEDGER_THREAD);
    write("people/sam-field.md", SAM);
    write("people/priya-nair.md", PRIYA);
    write("projects/payments-platform.md", &platform());
    write("decisions/retry-policy.md", &retry_policy());
    write(".exograph/authors/deadbeef.md", TAMPERED_RECORD);

    // Hop 1: an assistant reads two sources and writes a decision note.
    let window = vault::append(
        root,
        &Writer {
            caller: caller(root, Some("claude-code")),
            session: "a1a1a1a1a1a1",
            session_started: time("2026-09-15T09:00:00Z"),
            seq: 1,
            client: Some("claude-code 2.1.332"),
            now: time("2026-09-15T09:30:00Z"),
            today: date("2026-09-15"),
        },
        &request(json!({
            "note": "decisions/refund-window.md",
            "title": "Refund window",
            "type": "decision",
            "model": "anthropic/claude-fable-5-2",
            "observations": [
                { "category": "decision", "text": "The refund window is 30 days",
                  "provenance": "stated", "effective_from": "2026-09-14", "date": "2026-09-14",
                  "sources": [{ "title": "Payments sync 2026-09-14", "at": "m1" }] },
                { "category": "rule",
                  "text": format!("A refund request older than the window is declined automatically, in code://{PAYMENTS}/src/refund.rs#RefundService.check_window@{COMMIT}"),
                  "provenance": "inferred", "date": "2026-09-15",
                  "sources": [{ "title": "Refund policy handbook", "at": "p.7" }] }
            ],
            "relations": [{ "type": "applies_to", "target": "Payments Platform" }]
        })),
        &ReadSet {
            code: vec![],
            commits: vec![],
            notes: read_notes(
                root,
                &["sources/meetings/payments-sync-2026-09-14.md", "sources/docs/refund-policy.md"],
            ),
            tools: tools(&[("read", 2), ("search", 2)]),
        },
        true,
    )
    .unwrap();

    // Hop 2: another assistant reads that note, and some code, and writes a project note.
    let migration = vault::append(
        root,
        &Writer {
            caller: caller(root, Some("research-bot")),
            session: "b2b2b2b2b2b2",
            session_started: time("2026-10-03T14:00:00Z"),
            seq: 1,
            client: Some("some-client 0.3"),
            now: time("2026-10-03T14:20:00Z"),
            today: date("2026-10-03"),
        },
        &request(json!({
            "note": "projects/ledger-migration.md",
            "title": "Ledger Migration",
            "type": "project",
            "observations": [
                { "category": "fact", "text": "Refunds will be computed from ledger entries after the migration",
                  "provenance": "inferred", "date": "2026-09-14",
                  "sources": [{ "title": "Payments sync 2026-09-14", "at": "m4" }] },
                { "category": "status", "text": "Card payments are dual-written to the new ledger",
                  "provenance": "stated", "date": "2026-10-02",
                  "sources": [{ "title": "Ledger thread 2026-10-02", "at": "m1" }] },
                { "category": "risk",
                  "text": "The 30 day window in [[Refund window]] is checked against order data that the migration removes",
                  "provenance": "hunch", "date": "2026-10-03",
                  "sources": [{ "title": "sources/meetings/payments-sync-2026-09-14.md", "at": "m4" }] }
            ],
            "relations": [
                { "type": "depends_on", "target": "Refund window" },
                { "type": "part_of", "target": "Payments Platform" }
            ]
        })),
        &ReadSet {
            code: vec![format!(
                "code://{PAYMENTS}/src/refund.rs#RefundService.issue@{COMMIT}"
            )],
            commits: vec![format!("code://{PAYMENTS}@{COMMIT}")],
            notes: read_notes(root, &["decisions/refund-window.md"]),
            tools: tools(&[("links", 1), ("read", 3)]),
        },
        true,
    )
    .unwrap();

    // Hop 3: a third author reads the project note and writes a plan.
    let later = Writer {
        caller: caller(root, Some("claude-code")),
        session: "c3c3c3c3c3c3",
        session_started: time("2026-11-29T08:00:00Z"),
        seq: 1,
        client: Some("claude-code 2.2.0"),
        now: time("2026-11-29T08:10:00Z"),
        today: date("2026-11-29"),
    };
    let plan = vault::append(
        root,
        &later,
        &request(json!({
            "note": "projects/q1-plan.md",
            "title": "Q1 plan",
            "model": "anthropic/claude-fable-5-2",
            "observations": [
                { "category": "plan", "text": "Finish the migration in [[Ledger Migration]] before the refund window changes",
                  "provenance": "inferred", "date": "2026-11-28",
                  "sources": [{ "title": "Pricing review 2026-11-28", "at": "m4" }] }
            ],
            "relations": [{ "type": "follows", "target": "Ledger Migration" }]
        })),
        &ReadSet {
            code: vec![],
            commits: vec![],
            notes: read_notes(root, &["projects/ledger-migration.md"]),
            tools: tools(&[("read", 1), ("search", 4)]),
        },
        true,
    )
    .unwrap();

    // The same session then records that the first decision has been superseded.
    let supersede = vault::append(
        root,
        &Writer {
            seq: 2,
            now: time("2026-11-29T08:15:00Z"),
            ..later
        },
        &request(json!({
            "note": "decisions/refund-window.md",
            "expected_checksum": window.checksum,
            "model": "anthropic/claude-fable-5-2",
            "observations": [
                { "category": "superseded",
                  "text": format!("The window becomes 45 days, replacing [[Refund window#^{}]]", window.written[0].line_id),
                  "provenance": "stated", "effective_from": "2027-01-01", "date": "2026-11-28",
                  "sources": [{ "title": "Pricing review 2026-11-28", "at": "m4" }] }
            ]
        })),
        &ReadSet {
            code: vec![],
            commits: vec![],
            notes: read_notes(
                root,
                &["projects/ledger-migration.md", "decisions/refund-window.md"],
            ),
            tools: tools(&[("read", 2), ("search", 4)]),
        },
        true,
    )
    .unwrap();

    // The owner reviews what the assistants wrote.
    let review = vault::append(
        root,
        &Writer {
            caller: caller(root, Some("alex")),
            session: "d4d4d4d4d4d4",
            session_started: time("2026-12-02T17:00:00Z"),
            seq: 1,
            client: None,
            now: time("2026-12-02T17:05:00Z"),
            today: date("2026-12-02"),
        },
        &request(json!({
            "note": "reviews/2026-12-review.md",
            "title": "Review 2026-12",
            "type": "review",
            "observations": [
                { "category": "endorsed",
                  "text": format!("Checked against the refund handler [[Refund window#^{}]]", window.written[1].line_id),
                  "provenance": "stated", "unsourced": "review 2026-12-02" },
                { "category": "contradiction",
                  "text": format!("Bank transfers are not dual-written, so [[Ledger Migration#^{}]] holds for cards only", migration.written[1].line_id),
                  "provenance": "stated",
                  "sources": [{ "title": "Ledger thread 2026-10-02", "at": "m2" }] },
                { "category": "endorsed",
                  "text": format!("The order of work in [[projects/q1-plan.md#^{}]] is right", plan.written[0].line_id),
                  "provenance": "stated", "unsourced": "review 2026-12-02" }
            ]
        })),
        &ReadSet {
            code: vec![],
            commits: vec![],
            notes: read_notes(
                root,
                &[
                    "decisions/refund-window.md",
                    "projects/ledger-migration.md",
                    "projects/q1-plan.md",
                ],
            ),
            tools: tools(&[("read", 3)]),
        },
        true,
    )
    .unwrap();

    // A write that was logged and never reached its note: the process stopped between
    // the two steps. The indexer ignores it.
    let abandoned = json!({
        "v": 1, "id": "e5e5e5e5e5e5.1", "time": "2026-12-03T10:00:00Z",
        "session": "e5e5e5e5e5e5", "author": plan.author.id, "note": "projects/q1-plan.md",
        "before": plan.checksum, "after": format!("sha256:{}", "0".repeat(64)),
        "lines": ["- [plan] A line that never reached the note #hunch (by:claude-code@00000000 2026-12-03) (unsourced - owner fiat, nowhere) (2026-12-03)"],
        "served": { "code": [], "commits": [], "notes": [], "tools": {} }
    });
    write(
        ".exograph/writes/2026-12/e5e5e5e5e5e5.jsonl",
        &format!("{abandoned}\n"),
    );

    Written {
        window,
        migration,
        plan,
        supersede,
        review,
    }
}
