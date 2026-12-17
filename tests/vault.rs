//! The vault module from the outside: the fixture vault indexed, searched, read and
//! walked; anchors checked against a real repository; and the standing check that an
//! index built again from the same files is the same index.

mod vault_fixture;

use std::collections::BTreeMap;
use std::path::Path;

use exograph::git::testkit::TestRepo;
use exograph::mcp::types::{
    AuthorFilter, AuthorKind, AuthorOrigin, DriftBasis, DriftState, Hit, Link, LinkEnd, LinkKind,
    Loc, PointerType, Provenance, Scope,
};
use exograph::store::testkit::TestRoot;
use exograph::store::{
    Catalog, Root, SyncOptions, begin_write, set_vault_stats, sync_all, sync_vault, vault_stats,
};
use exograph::syntax::{Extracted, ParseStatus, Sym};
use exograph::text::{Pattern, SearchMode};
use exograph::util::{Oid, hex_encode, line_id, note_checksum};
use exograph::vault::{self, IndexReport, LinkSubject, NoteQuery, VaultStats};
use rusqlite::Connection;
use rusqlite::types::ValueRef;
use vault_fixture::*;

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

/// Runs the vault pass of the indexer and opens the catalog as a reader would.
fn index(t: &TestRoot) -> (VaultStats, Catalog) {
    let lease = t.lease();
    let stats = sync_vault(&t.root, &lease).unwrap();
    (stats, Catalog::open_ro(&t.root).unwrap())
}

/// The fixture vault, indexed.
fn indexed_fixture(dir: &Path) -> (TestRoot, Catalog) {
    let t = fixture_root(dir);
    let (_, catalog) = index(&t);
    (t, catalog)
}

/// Every row of a query, each value printed: text as it is, a blob as hex, NULL as `-`.
fn rows(conn: &Connection, sql: &str) -> Vec<String> {
    let mut stmt = conn.prepare(sql).unwrap();
    let width = stmt.column_count();
    let mut out = Vec::new();
    let mut query = stmt.query([]).unwrap();
    while let Some(row) = query.next().unwrap() {
        let cells: Vec<String> = (0..width)
            .map(|i| match row.get_ref(i).unwrap() {
                ValueRef::Null => "-".to_string(),
                ValueRef::Integer(n) => n.to_string(),
                ValueRef::Real(f) => f.to_string(),
                ValueRef::Text(t) => String::from_utf8_lossy(t).into_owned(),
                ValueRef::Blob(b) => hex_encode(b),
            })
            .collect();
        out.push(cells.join("|"));
    }
    out
}

/// Every vault table of a root's catalog, row by row, with note ids replaced by paths.
/// The catalog is opened as another process would open it: read-only, from disk.
fn dump(root: &Root) -> Vec<String> {
    let conn = &Connection::open_with_flags(
        root.catalog_path(),
        rusqlite::OpenFlags::SQLITE_OPEN_READ_ONLY,
    )
    .unwrap();
    let mut out = Vec::new();
    for (table, sql) in [
        (
            "note",
            "SELECT path, title, type, layer, author, checksum, lines FROM note ORDER BY path",
        ),
        ("author", "SELECT * FROM author ORDER BY id"),
        ("write", "SELECT * FROM \"write\" ORDER BY id"),
        (
            "write_read",
            "SELECT * FROM write_read ORDER BY write_id, ord",
        ),
        (
            "obs",
            "SELECT n.path, o.line, o.line_id, o.category, o.provenance, o.author_id, o.by_date,
                    o.obs_date, o.valid_from, o.valid_to, o.write_id
             FROM obs o JOIN note n ON n.id = o.note_id ORDER BY n.path, o.line",
        ),
        (
            "rel",
            "SELECT n.path, r.line, r.ord, r.type, r.target, t.path, r.to_line_id, r.at
             FROM rel r JOIN note n ON n.id = r.note_id LEFT JOIN note t ON t.id = r.to_note
             ORDER BY n.path, r.line, r.ord",
        ),
        (
            "link",
            "SELECT n.path, l.line, l.ord, l.repo, l.repo_id IS NOT NULL, l.path, l.fragment,
                    l.commit_oid, l.drift, l.basis, l.drift_head
             FROM link l JOIN note n ON n.id = l.note_id ORDER BY n.path, l.line, l.ord",
        ),
        (
            "meta",
            "SELECT key, value FROM meta WHERE key LIKE 'vault_%' ORDER BY key",
        ),
    ] {
        out.extend(rows(conn, sql).into_iter().map(|r| format!("{table}|{r}")));
    }
    // What a query can see of the full-text table: each note's terms and length.
    conn.execute_batch(
        "DROP TABLE IF EXISTS temp.terms;
         CREATE VIRTUAL TABLE temp.terms USING fts5vocab('main', 'note_text', 'instance');",
    )
    .unwrap();
    out.extend(
        rows(
            conn,
            "SELECT n.path, t.term, t.col, t.\"offset\" FROM temp.terms t JOIN note n ON n.id = t.doc
             ORDER BY 1, 3, 4",
        )
        .into_iter()
        .map(|r| format!("note_text|{r}")),
    );
    out.extend(
        rows(
            conn,
            "SELECT n.path, d.sz FROM note_text_docsize d JOIN note n ON n.id = d.id ORDER BY 1",
        )
        .into_iter()
        .map(|r| format!("note_text#doc|{r}")),
    );
    out
}

fn words(query: &str) -> NoteQuery {
    NoteQuery {
        pattern: Pattern {
            query: query.to_string(),
            mode: SearchMode::Words,
            case_sensitive: false,
        },
        ..NoteQuery::default()
    }
}

fn literal(query: &str) -> NoteQuery {
    NoteQuery {
        pattern: Pattern {
            query: query.to_string(),
            mode: SearchMode::Literal,
            case_sensitive: false,
        },
        ..NoteQuery::default()
    }
}

fn regex(query: &str) -> NoteQuery {
    NoteQuery {
        pattern: Pattern {
            query: query.to_string(),
            mode: SearchMode::Regex,
            case_sensitive: false,
        },
        ..NoteQuery::default()
    }
}

/// `(note, line)` of each hit; line 0 is a hit on the note as a whole.
fn places(hits: &[Hit]) -> Vec<(String, u32)> {
    hits.iter()
        .map(|h| match &h.loc {
            Loc::Note(n) => (n.note.clone(), n.lines.map_or(0, |l| l[0])),
            other => panic!("a note hit with the location {other:?}"),
        })
        .collect()
}

fn sorted(mut places: Vec<(String, u32)>) -> Vec<(String, u32)> {
    places.sort();
    places
}

fn at(note: &str, line: u32) -> (String, u32) {
    (note.to_string(), line)
}

fn search(t: &TestRoot, catalog: &Catalog, query: &NoteQuery) -> Vec<Hit> {
    vault::search(&catalog.conn, &t.root, query).unwrap()
}

/// `kind from-note:line -> to` for each link, short enough to read in an assertion.
fn edges(links: &[Link]) -> Vec<String> {
    let end = |end: &LinkEnd| match end {
        LinkEnd::Repo(r) => r.repo.clone(),
        LinkEnd::Loc(Loc::Commit(c)) => format!("{}@", c.repo),
        LinkEnd::Loc(Loc::Code(c)) => {
            let part = match (&c.symbol, c.lines) {
                (Some(s), _) => format!("#{s}"),
                (None, Some([a, b])) => format!("#L{a}-L{b}"),
                (None, None) => String::new(),
            };
            format!("{}/{}{part}", c.repo, c.path)
        }
        LinkEnd::Loc(Loc::Note(n)) => match n.lines {
            Some([line, _]) => format!("{}:{line}", n.note),
            None => n.note.clone(),
        },
    };
    links
        .iter()
        .map(|l| {
            let name = l
                .name
                .as_deref()
                .map(|n| format!(" {n}"))
                .unwrap_or_default();
            format!(
                "{} {}{name} {} -> {}",
                l.depth,
                l.kind,
                end(&l.from),
                end(&l.to)
            )
        })
        .collect()
}

const WINDOW: &str = "decisions/refund-window.md";
const RETRY: &str = "decisions/retry-policy.md";
const PRIYA: &str = "people/priya-nair.md";
const SAM: &str = "people/sam-field.md";
const MIGRATION: &str = "projects/ledger-migration.md";
const PLATFORM: &str = "projects/payments-platform.md";
const PLAN: &str = "projects/q1-plan.md";
const REVIEW: &str = "reviews/2026-12-review.md";
const THREAD: &str = "sources/chats/ledger-thread-2026-10-02.md";
const HANDBOOK: &str = "sources/docs/refund-policy.md";
const SYNC: &str = "sources/meetings/payments-sync-2026-09-14.md";
const PRICING: &str = "sources/meetings/pricing-review-2026-11-28.md";

// ---------------------------------------------------------------------------
// The fixture
// ---------------------------------------------------------------------------

/// `fixtures/vault/` is exactly what the generator writes. With
/// `EXOGRAPH_WRITE_FIXTURE=1` the test writes the directory instead of comparing it.
#[test]
fn the_committed_fixture_is_what_the_generator_writes() {
    let tmp = tempfile::tempdir().unwrap();
    let t = empty_root(&tmp.path().join("root"));
    write_fixture(&t.vault());
    let generated = files_under(&t.vault().vault_dir());
    if std::env::var_os("EXOGRAPH_WRITE_FIXTURE").is_some() {
        let _ = std::fs::remove_dir_all(fixture_dir());
        copy_dir(&t.vault().vault_dir(), &fixture_dir());
    }
    let committed = files_under(&fixture_dir());
    assert_eq!(
        committed.keys().collect::<Vec<_>>(),
        generated.keys().collect::<Vec<_>>()
    );
    for (path, bytes) in &generated {
        assert_eq!(
            String::from_utf8_lossy(&committed[path]),
            String::from_utf8_lossy(bytes),
            "{path}"
        );
    }
    assert_eq!(
        committed.keys().filter(|p| !p.starts_with('.')).count(),
        12,
        "a dozen notes"
    );
}

// ---------------------------------------------------------------------------
// Indexing
// ---------------------------------------------------------------------------

#[test]
fn the_fixture_indexes_to_the_expected_counts() {
    let tmp = tempfile::tempdir().unwrap();
    let t = fixture_root(&tmp.path().join("root"));
    let before = files_under(&t.vault().vault_dir());
    let (stats, catalog) = index(&t);
    // 4 sources and 8 derived notes. Observation lines: 3 + 2 + 3 + 3 + 3 + 10 + 1 + 3.
    // Defects: two lines of Priya's note and one of the platform note carry no tag, and
    // one of Sam's has a tag and no evidence. Every anchor is into a repository that
    // was never fetched.
    assert_eq!(
        stats,
        VaultStats {
            notes: 12,
            lines: 28,
            defects: 4,
            drifted: 7,
            rejected_authors: 1,
            oversize: 0,
            unreadable: 0,
        }
    );
    assert_eq!(
        vault_stats(&catalog.conn).unwrap(),
        stats,
        "what status reads"
    );
    assert_eq!(
        vault::index_report(&catalog.conn).unwrap(),
        IndexReport {
            rejected_authors: 1,
            ignored_writes: 1,
            skipped_files: 0
        }
    );
    assert_eq!(
        files_under(&t.vault().vault_dir()),
        before,
        "indexing writes nothing to the vault"
    );
    assert_eq!(
        rows(
            &catalog.conn,
            "SELECT path, title, type, layer, author, lines FROM note ORDER BY path"
        ),
        [
            "decisions/refund-window.md|Refund window|decision|derived|claude-code|18",
            "decisions/retry-policy.md|Retry policy|decision|derived|alex|15",
            "people/priya-nair.md|Priya Nair|-|derived|-|8",
            "people/sam-field.md|Sam Field|person|derived|claude|24",
            "projects/ledger-migration.md|Ledger Migration|project|derived|research-bot|19",
            // A double-quoted title wrapped onto a second line, and a single-quoted type.
            "projects/payments-platform.md|Payments Platform|project|derived|claude|39",
            "projects/q1-plan.md|Q1 plan|note|derived|claude-code|16",
            "reviews/2026-12-review.md|Review 2026-12|review|derived|alex|14",
            // No frontmatter: the title is the first heading.
            "sources/chats/ledger-thread-2026-10-02.md|Ledger thread 2026-10-02|-|source|-|8",
            "sources/docs/refund-policy.md|Refund policy handbook|document|source|-|9",
            "sources/meetings/payments-sync-2026-09-14.md|Payments sync 2026-09-14|meeting|source|-|13",
            "sources/meetings/pricing-review-2026-11-28.md|Pricing review 2026-11-28|meeting|source|-|10",
        ]
    );
    let checksum: Vec<u8> = catalog
        .conn
        .query_row("SELECT checksum FROM note WHERE path = ?1", [WINDOW], |r| {
            r.get(0)
        })
        .unwrap();
    assert_eq!(
        format!("sha256:{}", hex_encode(&checksum)),
        note_checksum(&before[WINDOW])
    );
}

#[test]
fn authors_are_records_or_implicit() {
    let tmp = tempfile::tempdir().unwrap();
    let (_t, catalog) = indexed_fixture(&tmp.path().join("root"));
    assert_eq!(
        rows(
            &catalog.conn,
            "SELECT id, kind, agent, model, model_trust, harness, harness_trust, origin FROM author ORDER BY agent, id"
        ),
        [
            // The owner's record, a version 2 record (contract 7.5) of the chain
            // `person:alex`. The legacy stamps `(by:alex ...)` resolve to the implicit
            // author of `alex`, whose id is the version 1 one: since version 2 the two
            // are two authors.
            "21087dc5|human|alex|-|-|-|-|record",
            "2911fed2|human|alex|-|-|-|-|implicit",
            // `claude` is a legacy name: [legacy] says it is an AI.
            "ec58aee9|ai|claude|-|-|-|-|implicit",
            "5d4553b9|ai|claude-code|anthropic/claude-fable-5-2|client-reported|claude-code 2.1.332|client-reported|record",
            // The frontmatter `author` of a note is a legacy name too. [legacy] does not
            // list these two; their [agents] tables give no kind, which is `ai`.
            "6458147d|ai|claude-code|-|-|-|-|implicit",
            // A new harness version is a new author.
            "d27ebabf|ai|claude-code|anthropic/claude-fable-5-2|client-reported|claude-code 2.2.0|client-reported|record",
            "565b99a4|ai|research-bot|example/research-1|configured|research-harness|configured|record",
            "e8541eef|ai|research-bot|-|-|-|-|implicit",
            // Lines that name no one.
            "b0bf8349|unknown|unknown|-|-|-|-|implicit",
        ]
    );
    // The tampered record (id deadbeef) is not an author.
    assert!(rows(&catalog.conn, "SELECT 1 FROM author WHERE id = 'deadbeef'").is_empty());
    // Every record answers to alex: its chain starts there, or alex owns its agent.
    assert!(
        rows(
            &catalog.conn,
            "SELECT 1 FROM author WHERE origin = 'record' AND chain NOT LIKE 'person:alex%' AND owners NOT LIKE '%=person:alex%'"
        )
        .is_empty()
    );
    // An implicit author (contract 7.5) is `person:<name>` for a name under [people],
    // else `agent:<name>`, with no owner: the line does not record one.
    assert_eq!(
        rows(
            &catalog.conn,
            "SELECT agent, actor, chain, owners FROM author WHERE origin = 'implicit' ORDER BY agent"
        ),
        [
            "alex|person:alex|person:alex|",
            "claude|agent:claude|agent:claude|",
            "claude-code|agent:claude-code|agent:claude-code|",
            "research-bot|agent:research-bot|agent:research-bot|",
            "unknown|agent:unknown|agent:unknown|",
        ]
    );
}

#[test]
fn observation_rows() {
    let tmp = tempfile::tempdir().unwrap();
    let (_t, catalog) = indexed_fixture(&tmp.path().join("root"));
    let obs = |note: &str| {
        rows(
            &catalog.conn,
            &format!(
                "SELECT o.line, o.category, o.provenance, o.author_id, o.by_date, o.obs_date,
                        o.valid_from, o.valid_to, o.write_id
                 FROM obs o JOIN note n ON n.id = o.note_id WHERE n.path = '{note}' ORDER BY o.line"
            ),
        )
    };
    assert_eq!(
        obs(WINDOW),
        [
            // Closed by the line that supersedes it, from that line's own start.
            "12|decision|stated|5d4553b9|2026-09-15|2026-09-14|2026-09-14|2027-01-01|a1a1a1a1a1a1.1",
            "13|rule|inferred|5d4553b9|2026-09-15|2026-09-15|2026-09-15|-|a1a1a1a1a1a1.1",
            "14|supersedes|stated|d27ebabf|2026-11-29|2026-11-28|2027-01-01|-|c3c3c3c3c3c3.2",
        ]
    );
    assert_eq!(
        obs(RETRY),
        [
            // A legacy stamp, a hand-written supersession, and no write behind either.
            "10|decision|stated|2911fed2|2026-03-02|2026-03-02|2026-03-02|2026-09-14|-",
            "11|superseded|stated|2911fed2|2026-09-14|2026-09-14|2026-09-14|-|-",
        ]
    );
    assert_eq!(
        obs(PRIYA),
        [
            // No tag, no stamp, no frontmatter author: unknown.
            "3|role|-|b0bf8349|-|-|-|-|-",
            "4|fact|stated|2911fed2|2026-09-14|2026-09-14|2026-09-14|-|-",
            "5|contact|-|b0bf8349|-|-|-|-|-",
        ]
    );
    assert_eq!(
        obs(SAM),
        [
            "15|role|stated|ec58aee9|2026-09-15|2026-09-14|2026-09-14|-|-",
            // No stamp: the note's frontmatter author. A month is valid from its first day.
            "16|preference|hunch|ec58aee9|-|2026-09|2026-09-01|-|-",
            "17|fact|inferred|ec58aee9|-|-|-|-|-",
        ]
    );
    let platform = obs(PLATFORM);
    assert_eq!(platform.len(), 10);
    assert_eq!(platform[3], "21|note|-|ec58aee9|2026-09-15|-|-|-|-");
    // @effective wins over the observation date, in both forms.
    assert_eq!(
        platform[4],
        "22|status|stated|ec58aee9|2026-11-29|2026-07-27|2026-06-10|2026-07-27|-"
    );
    assert_eq!(
        platform[5],
        "23|status|stated|ec58aee9|2026-11-29|2026-11-28|2026-07-27|-|-"
    );
    assert_eq!(
        platform[6],
        "24|rule|stated|2911fed2|2026-10-01|2026-10-01|2026-10-01|-|-"
    );
    assert_eq!(
        obs(REVIEW),
        [
            "12|endorsed|stated|21087dc5|2026-12-02|2026-12-02|2026-12-02|-|d4d4d4d4d4d4.1",
            "13|contradiction|stated|21087dc5|2026-12-02|2026-12-02|2026-12-02|-|d4d4d4d4d4d4.1",
            "14|endorsed|stated|21087dc5|2026-12-02|2026-12-02|2026-12-02|-|d4d4d4d4d4d4.1",
        ]
    );
    // Line ids are the contract's hash of the line, whoever wrote it.
    assert_eq!(
        rows(
            &catalog.conn,
            &format!(
                "SELECT o.line_id FROM obs o JOIN note n ON n.id = o.note_id WHERE n.path = '{RETRY}' AND o.line = 10"
            )
        ),
        [line_id(RETRY_OLD)]
    );
    // Nothing in a source is an observation, a pointer or an anchor.
    for table in ["obs", "rel", "link"] {
        assert!(
            rows(
                &catalog.conn,
                &format!("SELECT 1 FROM {table} t JOIN note n ON n.id = t.note_id WHERE n.layer = 'source'")
            )
            .is_empty(),
            "{table}"
        );
    }
}

#[test]
fn writes_come_from_the_log_and_abandoned_ones_are_ignored() {
    let tmp = tempfile::tempdir().unwrap();
    let (_t, catalog) = indexed_fixture(&tmp.path().join("root"));
    assert_eq!(
        rows(
            &catalog.conn,
            "SELECT id, author_id, session, time, note_path, n_lines FROM \"write\" ORDER BY id"
        ),
        [
            format!(
                "a1a1a1a1a1a1.1|5d4553b9|a1a1a1a1a1a1|{}|{WINDOW}|3",
                time("2026-09-15T09:30:00Z")
            ),
            format!(
                "b2b2b2b2b2b2.1|565b99a4|b2b2b2b2b2b2|{}|{MIGRATION}|5",
                time("2026-10-03T14:20:00Z")
            ),
            format!(
                "c3c3c3c3c3c3.1|d27ebabf|c3c3c3c3c3c3|{}|{PLAN}|2",
                time("2026-11-29T08:10:00Z")
            ),
            format!(
                "c3c3c3c3c3c3.2|d27ebabf|c3c3c3c3c3c3|{}|{WINDOW}|1",
                time("2026-11-29T08:15:00Z")
            ),
            format!(
                "d4d4d4d4d4d4.1|21087dc5|d4d4d4d4d4d4|{}|{REVIEW}|3",
                time("2026-12-02T17:05:00Z")
            ),
        ],
        "e5e5e5e5e5e5.1 was logged and never reached its note"
    );
    assert_eq!(
        rows(
            &catalog.conn,
            "SELECT ord, kind, target, pin FROM write_read WHERE write_id = 'b2b2b2b2b2b2.1' ORDER BY ord"
        ),
        [
            format!("0|code|code://{PAYMENTS}/src/refund.rs#RefundService.issue@{COMMIT}|-"),
            format!("1|commit|code://{PAYMENTS}@{COMMIT}|-"),
            // The note as it was served: before the later write changed it.
            format!(
                "2|note|{WINDOW}|{}",
                rows(
                    &catalog.conn,
                    "SELECT pin FROM write_read WHERE write_id = 'c3c3c3c3c3c3.2' AND target = 'decisions/refund-window.md'"
                )[0]
            ),
            "3|tool|links|1".to_string(),
            "4|tool|read|3".to_string(),
        ]
    );
}

#[test]
fn pointer_rows() {
    let tmp = tempfile::tempdir().unwrap();
    let (_t, catalog) = indexed_fixture(&tmp.path().join("root"));
    let rel = |note: &str| {
        rows(
            &catalog.conn,
            &format!(
                "SELECT r.line, r.ord, r.type, r.target, t.path, r.to_line_id, r.at
                 FROM rel r JOIN note n ON n.id = r.note_id LEFT JOIN note t ON t.id = r.to_note
                 WHERE n.path = '{note}' ORDER BY r.line, r.ord"
            ),
        )
    };
    let window_decision = rows(
        &catalog.conn,
        "SELECT line_id FROM obs o JOIN note n ON n.id = o.note_id WHERE n.path = 'decisions/refund-window.md' AND line = 12",
    )
    .remove(0);
    assert_eq!(
        rel(WINDOW),
        [
            format!("12|0|src|Payments sync 2026-09-14|{SYNC}|-|m1"),
            format!("13|0|src|Refund policy handbook|{HANDBOOK}|-|p.7"),
            format!("14|0|supersedes|Refund window|{WINDOW}|{window_decision}|-"),
            format!("14|1|src|Pricing review 2026-11-28|{PRICING}|-|m4"),
            format!("18|0|applies_to|Payments Platform|{PLATFORM}|-|-"),
        ]
    );
    assert_eq!(
        rel(PRIYA),
        [
            format!("4|0|src|Payments sync 2026-09-14|{SYNC}|-|m6"),
            format!("7|0|works_on|Ledger Migration|{MIGRATION}|-|-"),
            // No note has this title.
            "8|0|reports_to|Alex Moreau|-|-|-".to_string(),
        ]
    );
    let platform = rel(PLATFORM);
    // Links in prose are mentions; `[[target|shown]]` points at the target.
    assert_eq!(
        platform[0],
        format!("13|0|mentions|Ledger Migration|{MIGRATION}|-|-")
    );
    assert_eq!(
        platform[1],
        format!("14|0|mentions|Refund policy handbook|{HANDBOOK}|-|-")
    );
    // The three positions a citation can carry.
    assert!(platform.contains(&format!("19|0|src|Payments sync 2026-09-14|{SYNC}|-|m2")));
    assert!(platform.contains(&format!(
        "23|0|src|Pricing review 2026-11-28|{PRICING}|-|2026-11-28"
    )));
    assert!(platform.contains(&format!("24|0|src|Refund policy handbook|{HANDBOOK}|-|p.3")));
    assert_eq!(
        platform.len(),
        10,
        "nothing from the fenced block: {platform:#?}"
    );
    // A target may be a path, and a pointer may name its note by path.
    assert!(rel(MIGRATION).contains(&format!("14|1|src|{SYNC}|{SYNC}|-|m4")));
    let review = rel(REVIEW);
    assert_eq!(review.len(), 4);
    assert!(review[0].starts_with(&format!("12|0|endorses|Refund window|{WINDOW}|")));
    assert!(review[1].starts_with(&format!("13|0|contradicts|Ledger Migration|{MIGRATION}|")));
    assert!(review[3].starts_with(&format!("14|0|endorses|{PLAN}|{PLAN}|")));
}

#[test]
fn anchor_rows() {
    let tmp = tempfile::tempdir().unwrap();
    let (_t, catalog) = indexed_fixture(&tmp.path().join("root"));
    assert_eq!(
        rows(
            &catalog.conn,
            "SELECT n.path, l.line, l.ord, l.repo, l.path, l.fragment, l.commit_oid, l.drift, l.basis, l.drift_head
             FROM link l JOIN note n ON n.id = l.note_id ORDER BY n.path, l.line, l.ord"
        ),
        [
            format!("{WINDOW}|13|0|{PAYMENTS}|src/refund.rs|RefundService.check_window|{COMMIT}|unresolved|symbol|-"),
            format!("{PLATFORM}|18|0|{PAYMENTS}|src/refund.rs|RefundService.issue|{COMMIT}|unresolved|symbol|-"),
            format!("{PLATFORM}|19|0|{PAYMENTS}|src/retry.rs|L12-L40|{COMMIT}|unresolved|lines|-"),
            // The path is stored decoded.
            format!("{PLATFORM}|20|0|{PAYMENTS}|config/settlement jobs.toml|-|{COMMIT}|unresolved|blob|-"),
            // A whole commit has an empty path.
            format!("{PLATFORM}|21|0|{PAYMENTS}||-|{COMMIT}|unresolved|blob|-"),
            // Not a configured repository: its id is the first three segments.
            format!("{PLATFORM}|26|0|example.test/acme/fraud|src/retry.rs|-|0123456789abcdef0123456789abcdef01234567|unresolved|blob|-"),
            // A short commit that no mirror resolves is stored as the digits written.
            format!("{PLATFORM}|27|0|{PAYMENTS}|README.md|-|3c9d0e10|unresolved|blob|-"),
        ]
    );
}

#[test]
fn a_vault_that_is_not_there_is_empty() {
    let tmp = tempfile::tempdir().unwrap();
    let t = empty_root(&tmp.path().join("root"));
    // Neither the fixture's vault nor the organisation's is on disk.
    let vaults = [t.vault().vault_dir(), t.root.vault_dir()];
    for vault in &vaults {
        std::fs::remove_dir(vault).unwrap();
    }
    let (stats, catalog) = index(&t);
    assert_eq!(stats, VaultStats::default());
    for table in [
        "note",
        "author",
        "\"write\"",
        "write_read",
        "obs",
        "rel",
        "link",
        "note_text_docsize",
    ] {
        assert!(
            rows(&catalog.conn, &format!("SELECT 1 FROM {table}")).is_empty(),
            "{table}"
        );
    }
    assert!(
        vaults.iter().all(|vault| !vault.exists()),
        "indexing creates nothing"
    );
    assert!(search(&t, &catalog, &words("anything")).is_empty());
    let err = vault::read(&catalog.conn, &t.root, "a.md", None, 10, false).unwrap_err();
    assert_eq!(err.code(), "not_found");
}

#[test]
fn odd_files_are_skipped_or_read_and_never_stop_the_pass() {
    let tmp = tempfile::tempdir().unwrap();
    let t = empty_root(&tmp.path().join("root"));
    let vault = t.vault().vault_dir();
    let outside = tmp.path().join("outside");
    std::fs::create_dir_all(outside.join("dir")).unwrap();
    std::fs::write(
        outside.join("secret.md"),
        "- [fact] outside the vault #stated\n",
    )
    .unwrap();
    std::fs::write(outside.join("dir/inner.md"), "# Inner\n").unwrap();

    t.write_note("empty.md", "");
    t.write_note("only-newlines.md", "\n\n\n");
    t.write_note(
        "deep/er/and/deeper/note.md",
        "# Deep\n\n- [fact] found #stated (unsourced - owner fiat, test)\n",
    );
    t.write_note(
        ".obsidian/workspace.md",
        "- [fact] in a dot directory #stated\n",
    );
    t.write_note(
        "projects/.trash/old.md",
        "- [fact] in a nested dot directory #stated\n",
    );
    t.write_note("notes.txt", "- [fact] not markdown #stated\n");
    t.write_note("UPPER.MD", "- [fact] another extension #stated\n");
    t.write_note(".hidden.md", "# Hidden file\n");
    t.write_note("crlf.md", "# Windows\r\n\r\n- [fact] line ends #stated (unsourced - owner fiat, test) (2026-01-02)\r\n");
    std::fs::write(
        vault.join("latin1.md"),
        b"# Caf\xe9\n\n- [fact] not utf-8 \xff\xfe #stated (unsourced - owner fiat, test)\n",
    )
    .unwrap();
    std::fs::write(vault.join("binary.md"), [0u8, 159, 146, 150, 0, 10, 0]).unwrap();
    std::fs::write(vault.join("huge.md"), vec![b'a'; 9 * 1024 * 1024]).unwrap();
    std::fs::write(
        vault.join("long-line.md"),
        format!("- [fact] {} #stated\n", "word ".repeat(200_000)),
    )
    .unwrap();
    #[cfg(unix)]
    {
        std::os::unix::fs::symlink(outside.join("secret.md"), vault.join("link.md")).unwrap();
        std::os::unix::fs::symlink(outside.join("dir"), vault.join("linked-dir")).unwrap();
        std::os::unix::fs::symlink(vault.join("nowhere.md"), vault.join("dangling.md")).unwrap();
    }
    // Junk where the authors and the log should be.
    t.write_note(".exograph/authors/not-an-id.md", "junk");
    t.write_note(
        ".exograph/writes/2026-01/aaaaaaaaaaaa.jsonl",
        "junk\n{\"v\":1}\n",
    );
    t.write_note(".exograph/writes/stray.txt", "junk");

    let (stats, catalog) = index(&t);
    assert_eq!(
        rows(
            &catalog.conn,
            "SELECT path, title, lines FROM note ORDER BY path"
        ),
        [
            ".hidden.md|Hidden file|1",
            "binary.md|binary|2",
            "crlf.md|Windows|3",
            "deep/er/and/deeper/note.md|Deep|3",
            "empty.md|empty|0",
            // Read lossily: the bytes that are not UTF-8 become U+FFFD.
            "latin1.md|Caf\u{fffd}|3",
            "long-line.md|long-line|1",
            "only-newlines.md|only-newlines|3",
        ]
    );
    assert_eq!(stats.notes, 8);
    assert_eq!(stats.lines, 4);
    let report = vault::index_report(&catalog.conn).unwrap();
    assert_eq!(report.rejected_authors, 1);
    assert_eq!(report.ignored_writes, 2);
    // The note over the size limit, and on unix the three symbolic links.
    assert_eq!(report.skipped_files, if cfg!(unix) { 4 } else { 1 });
    assert_eq!(
        rows(
            &catalog.conn,
            "SELECT o.obs_date FROM obs o JOIN note n ON n.id = o.note_id WHERE n.path = 'crlf.md'"
        ),
        ["2026-01-02"]
    );
    // Nothing outside the vault was read.
    assert!(search(&t, &catalog, &words("outside")).is_empty());
    assert!(search(&t, &catalog, &words("Inner")).is_empty());
    // Reads of odd files do not fail either.
    for note in [
        "empty.md",
        "binary.md",
        "latin1.md",
        "long-line.md",
        "crlf.md",
    ] {
        vault::read(&catalog.conn, &t.root, note, None, 5, true).unwrap();
    }
    let empty = vault::read(&catalog.conn, &t.root, "empty.md", None, 5, true).unwrap();
    assert_eq!(empty.text, "");
    assert!(!empty.truncated);
    for refused in [
        "link.md",
        "linked-dir/inner.md",
        ".obsidian/workspace.md",
        "huge.md",
        "../outside/secret.md",
    ] {
        let err = vault::read(&catalog.conn, &t.root, refused, None, 5, false).unwrap_err();
        assert_eq!(err.code(), "not_found", "{refused}");
    }
}

// ---------------------------------------------------------------------------
// Rebuild equality
// ---------------------------------------------------------------------------

/// Answers to a fixed set of calls, as JSON.
fn answers(t: &TestRoot, catalog: &Catalog) -> Vec<String> {
    let conn = &catalog.conn;
    let json = |value: &dyn erased::Json| value.json();
    let mut out = Vec::new();
    for query in [
        words("refund window"),
        NoteQuery {
            detailed: true,
            ..words("ledger migration")
        },
        NoteQuery {
            detailed: true,
            ..literal("dual-writ")
        },
        regex(r"^m\d+ Priya"),
        NoteQuery {
            kinds: vec!["decision".into()],
            as_of: Some(date("2026-12-01")),
            ..words("refund")
        },
    ] {
        out.push(json(&vault::search(conn, &t.root, &query).unwrap()));
        out.push(json(
            &vault::search_groups(conn, &t.root, &query, "author").unwrap(),
        ));
    }
    for note in [WINDOW, "Payments Platform", THREAD, REVIEW] {
        out.push(json(
            &vault::read(conn, &t.root, note, None, 400, true).unwrap(),
        ));
    }
    out.push(json(
        &vault::notes_citing(conn, PAYMENTS, "", None).unwrap(),
    ));
    for subject in [
        LinkSubject::Note {
            vault: None,
            note: PLAN.into(),
            line_id: None,
        },
        LinkSubject::Note {
            vault: None,
            note: "Refund window".into(),
            line_id: None,
        },
        LinkSubject::Code {
            repo: PAYMENTS.into(),
            path: None,
            symbol: None,
        },
    ] {
        let links = vault::links_walk(conn, &t.root, &subject, true, true, &[], 3, true).unwrap();
        out.push(json(&vault::link_groups(conn, &links, "author").unwrap()));
        out.push(json(&links));
    }
    out
}

mod erased {
    /// Anything that prints as JSON, so that one list can hold every kind of answer.
    pub trait Json {
        fn json(&self) -> String;
    }
    impl<T: serde::Serialize> Json for T {
        fn json(&self) -> String {
            serde_json::to_string(self).unwrap()
        }
    }
}

/// KICKOFF rule 8 for the vault tables: an index deleted and built again from the same
/// files holds the same rows and gives the same answers; so does an index that followed
/// the vault through changes, against one built from nothing at the end.
#[test]
fn delete_and_rebuild_gives_the_same_rows_and_answers() {
    let tmp = tempfile::tempdir().unwrap();
    let (t, catalog) = indexed_fixture(&tmp.path().join("root"));
    let first = dump(&t.root);
    let first_answers = answers(&t, &catalog);
    assert!(first.len() > 200 && first_answers.iter().all(|a| a.len() > 2));
    drop(catalog);

    // A second pass over the same files changes nothing.
    let (_, catalog) = index(&t);
    assert_eq!(dump(&t.root), first);
    drop(catalog);

    // Delete the index and build it again.
    std::fs::remove_dir_all(t.root.index_dir()).unwrap();
    let (_, catalog) = index(&t);
    assert_eq!(dump(&t.root), first);
    assert_eq!(answers(&t, &catalog), first_answers);
    drop(catalog);

    // The vault changes: a note is edited, one is added, one is deleted, and a write
    // lands. The index that followed equals one that never saw the earlier state.
    let vault = t.vault().vault_dir();
    let edited = std::fs::read_to_string(vault.join(SAM)).unwrap().replace(
        "#hunch (2026-09)",
        "#stated (unsourced - owner fiat, lunch) (2026-10)",
    );
    std::fs::write(vault.join(SAM), edited).unwrap();
    t.write_note("people/alex-moreau.md", "# Alex Moreau\n\n- [role] Owns the payments roadmap #stated (by:alex 2026-12-05) (unsourced - owner fiat, self) (2026-12-05)\n");
    std::fs::remove_file(vault.join(RETRY)).unwrap();
    let current = vault::read(
        &Catalog::open_ro(&t.root).unwrap().conn,
        &t.root,
        PLAN,
        None,
        400,
        false,
    )
    .unwrap();
    let Loc::Note(plan) = current.loc else {
        panic!()
    };
    vault::append(
        &t.root,
        &vault::Writer {
            caller: vault_fixture::caller(&t.root, Some("claude-code")),
            session: "f6f6f6f6f6f6",
            session_started: time("2026-12-06T10:00:00Z"),
            seq: 1,
            client: Some("claude-code 2.2.0"),
            now: time("2026-12-06T10:01:00Z"),
            today: date("2026-12-06"),
        },
        &serde_json::from_value(serde_json::json!({
            "note": PLAN,
            "expected_checksum": plan.checksum,
            "model": "anthropic/claude-fable-5-2",
            "observations": [{ "category": "status", "text": "The plan was reviewed by [[Alex Moreau]]",
                "provenance": "stated", "unsourced": "standup 2026-12-06" }]
        }))
        .unwrap(),
        &Default::default(),
        false,
    )
    .unwrap();
    let (stats, catalog) = index(&t);
    let followed = dump(&t.root);
    let followed_answers = answers(&t, &catalog);
    assert_ne!(followed, first);
    assert_eq!(stats.notes, 12);
    assert_eq!(stats.defects, 3, "Sam's line has evidence now");
    // The pointer to a title that had no note resolves now that the note exists.
    assert!(followed.contains(&format!(
        "rel|{PRIYA}|8|0|reports_to|Alex Moreau|people/alex-moreau.md|-|-"
    )));

    let fresh = empty_root(&tmp.path().join("fresh"));
    copy_dir(&vault, &fresh.vault().vault_dir());
    let (_, fresh_catalog) = index(&fresh);
    assert_eq!(dump(&fresh.root), followed);
    assert_eq!(answers(&fresh, &fresh_catalog), followed_answers);
}

// ---------------------------------------------------------------------------
// search
// ---------------------------------------------------------------------------

#[test]
fn words_are_ranked_and_in_contract_order() {
    let tmp = tempfile::tempdir().unwrap();
    let (t, catalog) = indexed_fixture(&tmp.path().join("root"));
    let hits = search(&t, &catalog, &words("refund window"));
    assert!(hits.iter().all(|h| h.scope == Scope::Notes));
    assert!(
        hits.iter().all(|h| h.text.is_none() && h.line.is_none()),
        "concise"
    );
    // The note titled with both words comes first, as a hit on the note itself.
    assert_eq!(places(&hits)[0], at(WINDOW, 0));
    // Only notes that hold every word; lines that hold any of them.
    let notes: std::collections::BTreeSet<String> =
        places(&hits).into_iter().map(|p| p.0).collect();
    assert_eq!(
        notes.into_iter().collect::<Vec<_>>(),
        [WINDOW, MIGRATION, PLAN, REVIEW, HANDBOOK, SYNC, PRICING]
    );
    assert!(places(&hits).contains(&at(WINDOW, 12)));
    assert!(places(&hits).contains(&at(HANDBOOK, 8)), "a source line");
    assert!(
        !places(&hits).contains(&at(PLATFORM, 24)),
        "the platform note never says window"
    );
    // Score descending, then path and line ascending.
    for pair in hits.windows(2) {
        let (a, b) = (&pair[0], &pair[1]);
        let (pa, pb) = (
            places(std::slice::from_ref(a)),
            places(std::slice::from_ref(b)),
        );
        assert!(
            a.score > b.score || (a.score == b.score && pa < pb),
            "{pa:?} {} before {pb:?} {}",
            a.score,
            b.score
        );
    }
    assert!(hits.iter().all(|h| h.score > 0.0));
    // A limit keeps the best.
    let top = search(
        &t,
        &catalog,
        &NoteQuery {
            limit: 3,
            ..words("refund window")
        },
    );
    assert_eq!(places(&top), places(&hits)[..3]);
    // A word matches as a word or the start of one, whatever its case.
    assert_eq!(
        places(&search(&t, &catalog, &words("IDEMPOT"))),
        [at(SAM, 17), at(SYNC, 12)]
    );
    assert!(
        search(&t, &catalog, &words("dempotency")).is_empty(),
        "not the middle of a word"
    );
    assert!(
        search(&t, &catalog, &words("refund zebra")).is_empty(),
        "every word must be there"
    );
    // A word that holds no letter or digit is not in the word index; it is still looked
    // for in the text, like every other word.
    assert!(!search(&t, &catalog, &words("- refund")).is_empty());
    assert!(search(&t, &catalog, &words("-> refund")).is_empty());
    // A fenced line is in the note's text, and is not an observation.
    assert!(
        search(
            &t,
            &catalog,
            &NoteQuery {
                path: Some(PLATFORM.into()),
                ..words("fenced")
            }
        )
        .is_empty()
    );
}

#[test]
fn literal_and_regex_are_checked_against_the_text() {
    let tmp = tempfile::tempdir().unwrap();
    let (t, catalog) = indexed_fixture(&tmp.path().join("root"));
    assert_eq!(
        places(&search(&t, &catalog, &literal("dual-writ"))),
        [
            at(MIGRATION, 13),
            at(REVIEW, 13),
            at(THREAD, 3),
            at(THREAD, 4)
        ]
    );
    assert_eq!(
        places(&search(&t, &catalog, &literal("ual-writ"))),
        [
            at(MIGRATION, 13),
            at(REVIEW, 13),
            at(THREAD, 3),
            at(THREAD, 4)
        ],
        "a literal is a substring"
    );
    let exact = NoteQuery {
        pattern: Pattern {
            query: "Dual".into(),
            mode: SearchMode::Literal,
            case_sensitive: true,
        },
        ..NoteQuery::default()
    };
    assert!(search(&t, &catalog, &exact).is_empty());
    let cased = |query: &str, case_sensitive: bool| {
        let pattern = Pattern {
            query: query.into(),
            mode: SearchMode::Words,
            case_sensitive,
        };
        places(&search(
            &t,
            &catalog,
            &NoteQuery {
                pattern,
                ..NoteQuery::default()
            },
        ))
    };
    assert_eq!(
        sorted(cased("quotes", false)),
        [at(PLATFORM, 22), at(PRICING, 8)]
    );
    assert_eq!(cased("Quotes", true), [at(PLATFORM, 22)]);
    assert_eq!(cased("quotes", true), [at(PRICING, 8)]);
    assert_eq!(
        places(&search(&t, &catalog, &regex(r"^m\d+ Priya"))),
        [
            at(THREAD, 3),
            at(THREAD, 5),
            at(SYNC, 10),
            at(SYNC, 13),
            at(PRICING, 8)
        ]
    );
    assert_eq!(
        places(&search(&t, &catalog, &regex(r"@effective\[[^)]*\)"))),
        [at(PLATFORM, 22)]
    );
    // A title is a place to match too.
    assert_eq!(
        places(&search(&t, &catalog, &literal("Q1 plan"))),
        [at(PLAN, 0)]
    );
    // In a derived note only observation lines are hits: not prose, not relations.
    assert!(search(&t, &catalog, &literal("charges, refunds and settles")).is_empty());
    assert!(search(&t, &catalog, &literal("works_with")).is_empty());
    for bad in [regex("("), words(""), words("   "), literal("")] {
        let err = vault::search(&catalog.conn, &t.root, &bad).unwrap_err();
        assert_eq!(err.code(), "invalid_argument");
    }
}

#[test]
fn filters_are_conditions_on_observation_lines() {
    let tmp = tempfile::tempdir().unwrap();
    let (t, catalog) = indexed_fixture(&tmp.path().join("root"));
    let with = |query: NoteQuery| sorted(places(&search(&t, &catalog, &query)));
    let author = |filter: AuthorFilter, query: &str| {
        with(NoteQuery {
            author: Some(filter),
            ..words(query)
        })
    };

    // kind: the category.
    assert_eq!(
        with(NoteQuery {
            kinds: vec!["decision".into()],
            ..words("refund")
        }),
        [at(WINDOW, 12)]
    );
    assert_eq!(
        with(NoteQuery {
            kinds: vec!["decision".into(), "rule".into()],
            ..words("refund")
        }),
        [at(WINDOW, 12), at(WINDOW, 13), at(PLATFORM, 24)]
    );
    // path: a glob on the vault path.
    assert_eq!(
        with(NoteQuery {
            path: Some("people".into()),
            ..words("ledger")
        }),
        [at(PRIYA, 3)]
    );
    assert_eq!(
        with(NoteQuery {
            path: Some("sources/**/*.md".into()),
            ..literal("dual-writ")
        }),
        [at(THREAD, 3), at(THREAD, 4)]
    );
    assert_eq!(
        with(NoteQuery {
            path: Some("sources/chats".into()),
            kinds: vec!["note".into()],
            ..words("source")
        }),
        [],
        "a source has no categories, so a kind filter leaves nothing of it"
    );

    // author: every field of the filter.
    let human = AuthorFilter {
        kind: Some(AuthorKind::Human),
        ..Default::default()
    };
    assert_eq!(author(human, "refund"), [at(PLATFORM, 24), at(REVIEW, 12)]);
    let agent = AuthorFilter {
        agent: Some("claude-code".into()),
        ..Default::default()
    };
    assert_eq!(
        author(agent, "refund"),
        [at(WINDOW, 12), at(WINDOW, 13), at(WINDOW, 14), at(PLAN, 12)]
    );
    let id = AuthorFilter {
        id: Some("d27ebabf".into()),
        ..Default::default()
    };
    assert_eq!(author(id, "refund"), [at(WINDOW, 14), at(PLAN, 12)]);
    let model = AuthorFilter {
        model: Some("anthropic/*".into()),
        ..Default::default()
    };
    assert_eq!(
        author(model, "refund"),
        [at(WINDOW, 12), at(WINDOW, 13), at(WINDOW, 14), at(PLAN, 12)]
    );
    let model = AuthorFilter {
        model: Some("example/research-1".into()),
        ..Default::default()
    };
    assert_eq!(
        author(model, "refund"),
        [at(MIGRATION, 12), at(MIGRATION, 14)]
    );
    let model = AuthorFilter {
        model: Some("example/research".into()),
        ..Default::default()
    };
    assert_eq!(
        author(model, "refund"),
        [],
        "without the star a model matches whole"
    );
    let unknown = AuthorFilter {
        kind: Some(AuthorKind::Unknown),
        ..Default::default()
    };
    assert_eq!(author(unknown, "ledger"), [at(PRIYA, 3)]);
    let legacy_ai = AuthorFilter {
        kind: Some(AuthorKind::Ai),
        agent: Some("claude".into()),
        ..Default::default()
    };
    // The second of these says it in the path of its anchor.
    assert_eq!(
        author(legacy_ai, "retry"),
        [at(SAM, 15), at(PLATFORM, 19), at(PLATFORM, 26)]
    );
    let principal = AuthorFilter {
        principal: Some("alex".into()),
        ..Default::default()
    };
    assert_eq!(
        author(principal, "dual"),
        [at(MIGRATION, 13), at(REVIEW, 13)]
    );
    let other = AuthorFilter {
        principal: Some("sam".into()),
        ..Default::default()
    };
    assert_eq!(author(other, "dual"), []);
    // A note line has no person; that is a commit's author.
    let person = AuthorFilter {
        person: Some("alex".into()),
        ..Default::default()
    };
    assert_eq!(author(person, "refund"), []);

    // since and until: the line's own date, both ends included.
    let between = |since: Option<&str>, until: Option<&str>| {
        with(NoteQuery {
            since: since.map(date),
            until: until.map(date),
            ..words("ledger")
        })
    };
    assert_eq!(
        between(Some("2026-10-01"), Some("2026-10-31")),
        [at(MIGRATION, 13)]
    );
    assert_eq!(
        between(Some("2026-10-02"), Some("2026-10-02")),
        [at(MIGRATION, 13)]
    );
    assert_eq!(between(Some("2026-10-03"), Some("2026-11-27")), []);
    assert_eq!(
        between(Some("2026-11"), None),
        [at(PLAN, 12), at(REVIEW, 13)],
        "a month is its whole span"
    );
    assert_eq!(between(None, Some("2026-09-14")), [at(MIGRATION, 12)]);
    assert_eq!(between(Some("2030"), None), []);

    // as_of: lines valid on that day.
    let valid_on = |day: &str, kind: &str| {
        with(NoteQuery {
            kinds: vec![kind.into()],
            as_of: Some(date(day)),
            ..words("window")
        })
    };
    assert_eq!(valid_on("2026-09-13", "decision"), []);
    assert_eq!(valid_on("2026-09-14", "decision"), [at(WINDOW, 12)]);
    assert_eq!(valid_on("2026-12-31", "decision"), [at(WINDOW, 12)]);
    assert_eq!(
        valid_on("2027-01-01", "decision"),
        [],
        "closed by the line that supersedes it"
    );
    assert_eq!(valid_on("2026-12-31", "superseded"), []);
    assert_eq!(valid_on("2027-01-01", "superseded"), [at(WINDOW, 14)]);
    let cache = |day: &str| {
        with(NoteQuery {
            as_of: Some(date(day)),
            ..words("legacy cache")
        })
    };
    assert_eq!(cache("2026-06-09"), []);
    assert_eq!(cache("2026-07-26"), [at(PLATFORM, 22)]);
    assert_eq!(
        cache("2026-07-27"),
        [at(PLATFORM, 23)],
        "an @effective end is exclusive"
    );
}

#[test]
fn detailed_hits_carry_the_line() {
    let tmp = tempfile::tempdir().unwrap();
    let (t, catalog) = indexed_fixture(&tmp.path().join("root"));
    let hits = search(
        &t,
        &catalog,
        &NoteQuery {
            detailed: true,
            ..literal("declined automatically")
        },
    );
    assert_eq!(places(&hits), [at(WINDOW, 13), at(HANDBOOK, 8)]);
    let fixture = files_under(&fixture_dir());
    let window = String::from_utf8(fixture[WINDOW].clone()).unwrap();
    let line = window.lines().nth(12).unwrap();
    assert_eq!(
        hits[0].text.as_deref(),
        Some(&[line.to_string()][..]),
        "verbatim"
    );
    let obs = hits[0].line.as_ref().unwrap();
    assert_eq!(obs.loc.checksum, note_checksum(&fixture[WINDOW]));
    assert_eq!(obs.loc.line_id.as_deref(), Some(line_id(line).as_str()));
    assert_eq!(obs.category, "rule");
    assert_eq!(obs.provenance, Some(Provenance::Inferred));
    assert_eq!(obs.author.id, "5d4553b9");
    assert_eq!(obs.author.origin, AuthorOrigin::Record);
    assert_eq!(obs.written.as_deref(), Some("2026-09-15"));
    assert_eq!(obs.date.as_deref(), Some("2026-09-15"));
    assert_eq!(
        obs.valid
            .as_ref()
            .map(|v| (v.from.as_str(), v.to.as_deref())),
        Some(("2026-09-15", None))
    );
    assert_eq!(obs.sources.len(), 1);
    assert_eq!(
        (
            obs.sources[0].target.as_str(),
            obs.sources[0].at.as_deref(),
            obs.sources[0].resolved
        ),
        ("Refund policy handbook", Some("p.7"), true)
    );
    assert_eq!(obs.unsourced, None);
    assert_eq!(obs.anchors.len(), 1);
    assert_eq!(obs.anchors[0].drift, DriftState::Unresolved);
    assert_eq!(obs.anchors[0].basis, DriftBasis::Symbol);
    assert_eq!(obs.anchors[0].line, 13);
    assert_eq!(obs.write_id.as_deref(), Some("a1a1a1a1a1a1.1"));
    // A source line: the text, and no parsed line.
    assert_eq!(
        hits[1].text.as_deref(),
        Some(
            &[
                "p.7 A refund request older than the refund window is declined automatically."
                    .to_string()
            ][..]
        )
    );
    assert!(hits[1].line.is_none());
    // A defect is shown as it is: no tag is null, and the author is unknown.
    let hits = search(
        &t,
        &catalog,
        &NoteQuery {
            detailed: true,
            ..literal("Runs the ledger migration")
        },
    );
    let obs = hits[0].line.as_ref().unwrap();
    assert_eq!(obs.provenance, None);
    assert_eq!(
        (obs.author.kind, obs.author.actor_name()),
        (AuthorKind::Unknown, "unknown")
    );
    assert_eq!(obs.author.origin, AuthorOrigin::Implicit);
    assert!(
        obs.written.is_none()
            && obs.date.is_none()
            && obs.valid.is_none()
            && obs.write_id.is_none()
    );
    let json = serde_json::to_value(obs).unwrap();
    assert!(json["provenance"].is_null());
}

#[test]
fn hits_are_counted_in_groups() {
    let tmp = tempfile::tempdir().unwrap();
    let (t, catalog) = indexed_fixture(&tmp.path().join("root"));
    let groups = |query: &NoteQuery, by: &str| -> Vec<(String, u64)> {
        vault::search_groups(&catalog.conn, &t.root, query, by)
            .unwrap()
            .into_iter()
            .map(|g| (g.key, g.count))
            .collect()
    };
    let query = literal("dual-writ");
    // Count descending, then key ascending. A source line has no category and no author.
    // A path is keyed `<vault>:<path>` (contract 7.6): the same path may be a note in
    // several vaults.
    assert_eq!(
        groups(&query, "path"),
        [
            (format!("{VAULT}:{THREAD}"), 2),
            (format!("{VAULT}:{MIGRATION}"), 1),
            (format!("{VAULT}:{REVIEW}"), 1)
        ]
    );
    assert_eq!(
        groups(&query, "kind"),
        [
            (String::new(), 2),
            ("contradiction".to_string(), 1),
            ("status".to_string(), 1)
        ]
    );
    assert_eq!(
        groups(&query, "author"),
        [
            (String::new(), 2),
            ("alex@21087dc5".to_string(), 1),
            ("research-bot@565b99a4".to_string(), 1)
        ]
    );
    // Groups count every hit, whatever the limit of the query.
    let limited = NoteQuery {
        limit: 1,
        ..words("refund")
    };
    let all = search(&t, &catalog, &words("refund")).len() as u64;
    assert!(all > 10);
    for by in ["path", "kind", "author"] {
        assert_eq!(
            groups(&limited, by).iter().map(|g| g.1).sum::<u64>(),
            all,
            "{by}"
        );
    }
    let err = vault::search_groups(&catalog.conn, &t.root, &query, "lang").unwrap_err();
    assert_eq!(err.code(), "invalid_argument");
}

// ---------------------------------------------------------------------------
// read
// ---------------------------------------------------------------------------

#[test]
fn a_note_is_read_by_path_or_by_title() {
    let tmp = tempfile::tempdir().unwrap();
    let (t, catalog) = indexed_fixture(&tmp.path().join("root"));
    let read = |note: &str, lines, max, detailed| {
        vault::read(&catalog.conn, &t.root, note, lines, max, detailed)
    };
    let fixture = files_under(&fixture_dir());
    let text = String::from_utf8(fixture[WINDOW].clone()).unwrap();

    let whole = read(WINDOW, None, 400, false).unwrap();
    assert_eq!(whole.text, text, "verbatim");
    assert!(!whole.truncated && whole.next.is_none());
    let Loc::Note(loc) = &whole.loc else { panic!() };
    assert_eq!((loc.note.as_str(), loc.lines), (WINDOW, Some([1, 18])));
    assert_eq!(loc.checksum, note_checksum(&fixture[WINDOW]));
    assert!(whole.lines.is_none(), "concise");
    let drift = whole.drift.as_ref().unwrap();
    assert_eq!(drift.len(), 1);
    assert_eq!(
        (drift[0].line, drift[0].drift),
        (13, DriftState::Unresolved)
    );
    assert!(
        drift[0]
            .anchor
            .ends_with(&format!("#RefundService.check_window@{COMMIT}"))
    );

    for name in [
        "Refund window",
        "decisions/refund-window",
        " decisions/refund-window.md ",
    ] {
        assert_eq!(read(name, None, 400, false).unwrap(), whole, "{name:?}");
    }
    // A title in another case names the note when no title matches exactly.
    assert_eq!(read("refund window", None, 400, false).unwrap(), whole);
    for missing in ["No such note", "decisions", "decisions/", "", "sources"] {
        assert_eq!(
            read(missing, None, 400, false).unwrap_err().code(),
            "not_found",
            "{missing:?}"
        );
    }

    // A span, and a span cut by max_lines.
    let span = read(WINDOW, Some([12, 13]), 400, false).unwrap();
    assert_eq!(
        span.text,
        text.lines()
            .skip(11)
            .take(2)
            .map(|l| format!("{l}\n"))
            .collect::<String>()
    );
    let Loc::Note(loc) = &span.loc else { panic!() };
    assert_eq!(loc.lines, Some([12, 13]));
    let cut = read(WINDOW, Some([12, 14]), 2, true).unwrap();
    assert!(cut.truncated);
    assert_eq!(cut.next, Some([14, 14]));
    assert_eq!(cut.lines.as_ref().unwrap().len(), 2);
    let cut = read(WINDOW, None, 5, false).unwrap();
    assert_eq!((cut.truncated, cut.next), (true, Some([6, 18])));
    assert!(
        cut.drift.as_ref().unwrap().is_empty(),
        "the anchor is outside the span"
    );
    assert_eq!(cut.text.lines().count(), 5);
    // A span past the end is cut to the end; one that starts past it is an error.
    let Loc::Note(loc) = read(WINDOW, Some([17, 400]), 400, false).unwrap().loc else {
        panic!()
    };
    assert_eq!(loc.lines, Some([17, 18]));
    for bad in [[0, 3], [5, 4], [19, 30]] {
        assert_eq!(
            read(WINDOW, Some(bad), 400, false).unwrap_err().code(),
            "invalid_argument",
            "{bad:?}"
        );
    }

    // A source: text only.
    let source = read("Payments sync 2026-09-14", None, 400, true).unwrap();
    assert_eq!(source.text.as_bytes(), fixture[SYNC]);
    assert!(source.drift.is_none() && source.lines.is_none());
}

#[test]
fn a_detailed_read_lists_every_observation_line() {
    let tmp = tempfile::tempdir().unwrap();
    let (t, catalog) = indexed_fixture(&tmp.path().join("root"));
    let read = |note: &str| vault::read(&catalog.conn, &t.root, note, None, 400, true).unwrap();

    let window = read(WINDOW);
    let lines = window.lines.as_ref().unwrap();
    assert_eq!(
        lines
            .iter()
            .map(|l| l.loc.lines.unwrap()[0])
            .collect::<Vec<_>>(),
        [12, 13, 14]
    );
    assert_eq!(
        lines[0]
            .valid
            .as_ref()
            .map(|v| (v.from.as_str(), v.to.as_deref())),
        Some(("2026-09-14", Some("2027-01-01")))
    );
    assert_eq!(lines[2].category, "supersedes");
    assert_eq!(lines[2].author.id, "d27ebabf");
    assert_eq!(lines[2].pointers.len(), 1);
    assert_eq!(lines[2].pointers[0].type_, PointerType::Supersedes);
    assert_eq!(lines[2].pointers[0].target, "Refund window");
    assert_eq!(
        lines[2].pointers[0].line_id,
        lines[0].loc.line_id.clone().unwrap()
    );
    assert!(lines[2].pointers[0].resolved);
    assert_eq!(lines[2].write_id.as_deref(), Some("c3c3c3c3c3c3.2"));

    let review = read(REVIEW);
    let lines = review.lines.as_ref().unwrap();
    assert_eq!(
        lines
            .iter()
            .map(|l| (l.pointers[0].type_, l.pointers[0].resolved))
            .collect::<Vec<_>>(),
        [
            (PointerType::Endorses, true),
            (PointerType::Contradicts, true),
            (PointerType::Endorses, true)
        ]
    );
    assert_eq!(lines[0].unsourced.as_deref(), Some("review 2026-12-02"));
    assert!(lines[0].sources.is_empty());
    assert_eq!(lines[1].sources.len(), 1);
    assert_eq!(
        (lines[0].author.kind, lines[0].author.origin),
        (AuthorKind::Human, AuthorOrigin::Record)
    );

    let platform = read("Payments Platform");
    let lines = platform.lines.as_ref().unwrap();
    assert_eq!(lines.len(), 10);
    assert_eq!(platform.drift.as_ref().unwrap().len(), 6);
    // A legacy stamp: the implicit author of that name, with the kind [legacy] gives.
    assert_eq!(
        (
            lines[0].author.actor_name(),
            lines[0].author.kind,
            lines[0].author.origin
        ),
        ("claude", AuthorKind::Ai, AuthorOrigin::Implicit)
    );
    assert_eq!(lines[6].author.id, "2911fed2");
    assert_eq!(
        lines[2].unsourced.as_deref(),
        Some("walkthrough 2026-09-15")
    );
    assert_eq!(lines[5].sources[0].at.as_deref(), Some("2026-11-28"));
    assert!(lines.iter().all(|l| l.pointers.is_empty()));
    assert!(lines.iter().all(|l| l.sources.iter().all(|s| s.resolved)));
}

/// A title is matched as written first. When no note has it, case is ignored: one note
/// is that note, several are `ambiguous`. Frontmatter aliases are not looked at.
#[test]
fn a_replaced_line_names_the_lines_that_supersede_it() {
    let tmp = tempfile::tempdir().unwrap();
    let (t, catalog) = indexed_fixture(&tmp.path().join("root"));
    let read = |note: &str, lines: Option<[u32; 2]>, detailed: bool| {
        vault::read(&catalog.conn, &t.root, note, lines, 400, detailed).unwrap()
    };
    let locs = |locs: &[exograph::mcp::types::NoteLoc]| {
        locs.iter()
            .map(|l| (l.note.clone(), l.lines.unwrap()[0]))
            .collect::<Vec<_>>()
    };

    // Written by hand with the older category name, `[superseded]`: line 11 replaces
    // line 10, and the answer says so from line 10's side.
    let retry = read(RETRY, None, false);
    assert_eq!(
        retry
            .superseded
            .iter()
            .map(|s| (s.line, locs(&s.by)))
            .collect::<Vec<_>>(),
        [(10, vec![at(RETRY, 11)])]
    );
    let retry = read(RETRY, None, true);
    let lines = retry.lines.as_ref().unwrap();
    assert_eq!(locs(&lines[0].superseded_by), [at(RETRY, 11)]);
    assert_eq!(
        lines[0].superseded_by[0].line_id.as_deref(),
        lines[1].loc.line_id.as_deref()
    );
    assert!(lines[1].superseded_by.is_empty());
    assert_eq!(lines[1].category, "supersedes", "the older name, answered");

    // Written through note_append: line 14 replaces line 12.
    let window = read(WINDOW, None, false);
    assert_eq!(
        window
            .superseded
            .iter()
            .map(|s| (s.line, locs(&s.by)))
            .collect::<Vec<_>>(),
        [(12, vec![at(WINDOW, 14)])]
    );
    // A span without the replaced line lists nothing.
    assert!(read(WINDOW, Some([13, 14]), false).superseded.is_empty());

    // A search hit on the replaced line carries the lines that replace it, also concise.
    let hits = search(&t, &catalog, &literal("retried five times"));
    assert_eq!(places(&hits[..1]), [at(RETRY, 10)]);
    assert_eq!(locs(&hits[0].superseded_by), [at(RETRY, 11)]);
    let hits = search(&t, &catalog, &literal("capped at three"));
    assert!(hits[0].superseded_by.is_empty());

    // Either name filters for both.
    for kind in ["supersedes", "superseded"] {
        let hits = search(
            &t,
            &catalog,
            &NoteQuery {
                kinds: vec![kind.into()],
                ..regex(".")
            },
        );
        assert_eq!(
            sorted(places(&hits)),
            [at(WINDOW, 14), at(RETRY, 11)],
            "{kind}"
        );
    }
}

#[test]
fn a_title_in_another_case_names_the_note_when_no_title_matches_exactly() {
    let tmp = tempfile::tempdir().unwrap();
    let t = empty_root(&tmp.path().join("root"));
    t.write_note(
        "projects/pricing.md",
        "---\ntitle: Pricing Review\naliases: [Price talk]\n---\nfirst\n",
    );
    t.write_note("a/api.md", "---\ntitle: API\n---\nupper\n");
    t.write_note("b/api.md", "---\ntitle: Api\n---\nmixed\n");
    let (_, catalog) = index(&t);
    let read = |name: &str| vault::read(&catalog.conn, &t.root, name, None, 10, false);
    let path_of = |name: &str| -> String {
        let value = serde_json::to_value(read(name).unwrap().loc).unwrap();
        value["note"].as_str().unwrap().to_string()
    };

    for name in ["Pricing Review", "pricing review", "PRICING REVIEW"] {
        assert_eq!(path_of(name), "projects/pricing.md", "{name}");
    }
    // An exact title wins over one that differs in case.
    assert_eq!(path_of("API"), "a/api.md");
    assert_eq!(path_of("Api"), "b/api.md");
    // No exact title, and two that differ only in case: the caller chooses.
    let err = read("api").unwrap_err();
    assert_eq!(err.code(), "ambiguous", "{err}");
    assert_eq!(
        err.to_json()["error"]["candidates"]
            .as_array()
            .unwrap()
            .len(),
        2
    );
    // A part of a title, and an alias, name nothing.
    for name in ["Pricing", "Price talk"] {
        assert_eq!(read(name).unwrap_err().code(), "not_found", "{name}");
    }
}

#[test]
fn a_title_that_names_several_notes_is_ambiguous() {
    let tmp = tempfile::tempdir().unwrap();
    let t = empty_root(&tmp.path().join("root"));
    t.write_note("a/standup.md", "---\ntitle: Standup\n---\nfirst\n");
    t.write_note("b/standup-notes.md", "# Standup\n\nsecond\n");
    t.write_note(
        "c/other.md",
        "- see_also [[Standup]]\n- see_also [[b/standup-notes]]\n",
    );
    let (_, catalog) = index(&t);
    let err = vault::read(&catalog.conn, &t.root, "Standup", None, 10, false).unwrap_err();
    assert_eq!(err.code(), "ambiguous");
    let json = err.to_json();
    assert_eq!(
        json["error"]["candidates"]
            .as_array()
            .unwrap()
            .iter()
            .map(|c| c["note"].as_str().unwrap())
            .collect::<Vec<_>>(),
        ["a/standup.md", "b/standup-notes.md"]
    );
    assert!(
        json["error"]["candidates"][0]["checksum"]
            .as_str()
            .unwrap()
            .starts_with("sha256:")
    );
    // A path is never ambiguous, and a link to the title means the first in path order.
    assert_eq!(
        vault::read(
            &catalog.conn,
            &t.root,
            "b/standup-notes.md",
            None,
            10,
            false
        )
        .unwrap()
        .text,
        "# Standup\n\nsecond\n"
    );
    assert_eq!(
        rows(
            &catalog.conn,
            "SELECT r.line, t.path FROM rel r JOIN note t ON t.id = r.to_note ORDER BY r.line"
        ),
        ["1|a/standup.md", "2|b/standup-notes.md"]
    );
    let err = vault::links(
        &catalog.conn,
        &t.root,
        &LinkSubject::Note {
            vault: None,
            note: "Standup".into(),
            line_id: None,
        },
        true,
        true,
        false,
    )
    .unwrap_err();
    assert_eq!(err.code(), "ambiguous");
}

/// A reader process cannot index. What it serves of a note that changed since the last
/// vault pass comes from the file: the text, the checksum an append must present, and
/// the lines as they parse now.
#[test]
fn a_note_newer_than_the_catalog_is_read_from_its_file() {
    let tmp = tempfile::tempdir().unwrap();
    let (t, catalog) = indexed_fixture(&tmp.path().join("root"));
    let path = t.vault().vault_dir().join(WINDOW);
    let old = std::fs::read_to_string(&path).unwrap();
    // The owner edits the rule by hand and adds a line; nothing is indexed.
    let new_line = format!(
        "- [fact] The check moved to code://{PAYMENTS}/src/window.rs@{COMMIT} #stated (by:alex 2026-12-10) (2026-12-10)"
    );
    let new = old
        .replace("is declined automatically", "is declined by hand")
        .replace("\n\n## Relations", &format!("\n{new_line}\n\n## Relations"));
    std::fs::write(&path, &new).unwrap();
    t.write_note(
        "inbox/new.md",
        "# Brand new\n\n- [fact] written a moment ago #stated (unsourced - owner fiat, now)\n",
    );

    let read = vault::read(&catalog.conn, &t.root, WINDOW, None, 400, true).unwrap();
    assert_eq!(read.text, new);
    let Loc::Note(loc) = &read.loc else { panic!() };
    assert_eq!(
        loc.checksum,
        note_checksum(new.as_bytes()),
        "the checksum an append must present"
    );
    let lines = read.lines.as_ref().unwrap();
    assert_eq!(lines.len(), 4);
    // An untouched line keeps what the index knows about it.
    assert_eq!(lines[0].write_id.as_deref(), Some("a1a1a1a1a1a1.1"));
    assert_eq!(
        lines[0].valid.as_ref().unwrap().to.as_deref(),
        Some("2027-01-01")
    );
    // The edited line is a new line: a new id, and no write behind it.
    assert_ne!(lines[1].loc.line_id.as_deref(), Some("3db758c219f4"));
    assert_eq!(lines[1].write_id, None);
    assert_eq!(
        lines[1].author.id, "5d4553b9",
        "its stamp still names its author"
    );
    // The new line and its anchor, computed now.
    assert_eq!(lines[3].loc.lines, Some([15, 15]));
    assert_eq!(lines[3].author.id, "2911fed2");
    assert_eq!(lines[3].anchors.len(), 1);
    assert_eq!(lines[3].anchors[0].drift, DriftState::Unresolved);
    assert_eq!(read.drift.as_ref().unwrap().len(), 2);
    // The review still points at the old id of the edited line: it no longer resolves.
    let review = vault::read(&catalog.conn, &t.root, REVIEW, None, 400, true).unwrap();
    let pointers: Vec<bool> = review
        .lines
        .unwrap()
        .iter()
        .map(|l| l.pointers[0].resolved)
        .collect();
    assert_eq!(pointers, [false, true, true]);
    // A note the catalog has never seen is read by its path.
    let fresh = vault::read(&catalog.conn, &t.root, "inbox/new.md", None, 400, true).unwrap();
    assert_eq!(fresh.lines.unwrap().len(), 1);
    assert_eq!(
        vault::read(&catalog.conn, &t.root, "Brand new", None, 400, false)
            .unwrap_err()
            .code(),
        "not_found"
    );
    // Search reads the file too: the edited line is found by its new text only.
    assert_eq!(
        places(&search(&t, &catalog, &literal("declined by hand"))),
        [at(WINDOW, 13)]
    );
    assert_eq!(
        places(&search(&t, &catalog, &literal("declined automatically"))),
        [at(HANDBOOK, 8)]
    );
    drop(catalog);

    // After the next pass the catalog agrees with the files.
    let (stats, catalog) = index(&t);
    assert_eq!(stats.notes, 13);
    let again = vault::read(&catalog.conn, &t.root, WINDOW, None, 400, true).unwrap();
    assert_eq!(
        serde_json::to_value(&again).unwrap(),
        serde_json::to_value(&read).unwrap()
    );
}

// ---------------------------------------------------------------------------
// notes that cite code, and links
// ---------------------------------------------------------------------------

#[test]
fn observation_lines_that_cite_a_piece_of_code() {
    let tmp = tempfile::tempdir().unwrap();
    let (_t, catalog) = indexed_fixture(&tmp.path().join("root"));
    let citing = |repo: &str, path: &str, lines| -> Vec<(String, u32)> {
        vault::notes_citing(&catalog.conn, repo, path, lines)
            .unwrap()
            .into_iter()
            .map(|n| {
                assert!(n.checksum.starts_with("sha256:") && n.line_id.is_some());
                (n.note, n.lines.unwrap()[0])
            })
            .collect()
    };
    // In note path and line order.
    assert_eq!(
        citing(PAYMENTS, "", None),
        [
            at(WINDOW, 13),
            at(PLATFORM, 18),
            at(PLATFORM, 19),
            at(PLATFORM, 20),
            at(PLATFORM, 21),
            at(PLATFORM, 27)
        ]
    );
    assert_eq!(
        citing(PAYMENTS, "src", None),
        [at(WINDOW, 13), at(PLATFORM, 18), at(PLATFORM, 19)]
    );
    assert_eq!(
        citing(PAYMENTS, "src/", None),
        citing(PAYMENTS, "src", None)
    );
    assert_eq!(citing(PAYMENTS, "src/retry.rs", None), [at(PLATFORM, 19)]);
    assert_eq!(
        citing(PAYMENTS, "sr", None),
        [],
        "a directory, not a prefix of a name"
    );
    assert_eq!(
        citing(PAYMENTS, "config/settlement jobs.toml", None),
        [at(PLATFORM, 20)]
    );
    // A line span narrows line-span anchors; symbol anchors count for their whole file.
    assert_eq!(citing(PAYMENTS, "src/retry.rs", Some([1, 11])), []);
    assert_eq!(
        citing(PAYMENTS, "src/retry.rs", Some([40, 90])),
        [at(PLATFORM, 19)]
    );
    assert_eq!(
        citing(PAYMENTS, "src/refund.rs", Some([1, 5])),
        [at(WINDOW, 13), at(PLATFORM, 18)]
    );
    assert_eq!(
        citing(PAYMENTS, "src", Some([1, 5])),
        [],
        "a span is of one file"
    );
    assert_eq!(
        citing("example.test/acme/fraud", "", None),
        [at(PLATFORM, 26)]
    );
    assert_eq!(citing("example.test/acme/nothing", "", None), []);
}

#[test]
fn links_of_a_note_in_both_directions() {
    let tmp = tempfile::tempdir().unwrap();
    let (t, catalog) = indexed_fixture(&tmp.path().join("root"));
    let links = |subject: LinkSubject, out: bool, inc: bool| {
        vault::links(&catalog.conn, &t.root, &subject, out, inc, false).unwrap()
    };
    let note = |name: &str| LinkSubject::Note {
        vault: None,
        note: name.into(),
        line_id: None,
    };

    // Out of the plan: what its one line cites, mentions and was written after reading,
    // and its relation line.
    assert_eq!(
        edges(&links(note(PLAN), true, false)),
        [
            format!("1 evidence {PLAN}:12 -> {MIGRATION}"),
            format!("1 relation mentions {PLAN}:12 -> {MIGRATION}"),
            format!("1 relation src {PLAN}:12 -> {PRICING}"),
            format!("1 relation follows {PLAN}:16 -> {MIGRATION}"),
        ]
    );
    // Into the plan: the owner's endorsement of its line, and the review's author
    // having been served the note.
    assert_eq!(
        edges(&links(note("Q1 plan"), false, true)),
        [
            format!("1 evidence {REVIEW}:12 -> {PLAN}"),
            format!("1 evidence {REVIEW}:13 -> {PLAN}"),
            format!("1 evidence {REVIEW}:14 -> {PLAN}"),
            format!("1 relation endorses {REVIEW}:14 -> {PLAN}:12"),
        ]
    );
    assert_eq!(links(note(PLAN), false, false), []);
    assert_eq!(links(note(PLAN), true, true).len(), 8);

    // One line of a note: the decision that was later superseded.
    let decision = rows(
        &catalog.conn,
        "SELECT line_id FROM obs o JOIN note n ON n.id = o.note_id WHERE n.path = 'decisions/refund-window.md' AND line = 12",
    )
    .remove(0);
    let line = LinkSubject::Note {
        vault: None,
        note: WINDOW.into(),
        line_id: Some(decision.clone()),
    };
    assert_eq!(
        edges(&links(line.clone(), true, false)),
        [
            format!("1 evidence {WINDOW}:12 -> {HANDBOOK}"),
            format!("1 evidence {WINDOW}:12 -> {SYNC}"),
            format!("1 relation src {WINDOW}:12 -> {SYNC}"),
        ]
    );
    assert_eq!(
        edges(&links(line, false, true)),
        [format!("1 relation supersedes {WINDOW}:14 -> {WINDOW}:12")]
    );
    // An anchor edge carries its drift and the anchor as written.
    let out = links(note(WINDOW), true, false);
    let anchor = out.iter().find(|l| l.kind == LinkKind::Anchor).unwrap();
    assert_eq!(
        edges(std::slice::from_ref(anchor)),
        [format!(
            "1 anchor {WINDOW}:13 -> {PAYMENTS}/src/refund.rs#RefundService.check_window"
        )]
    );
    let drift = anchor.drift.as_ref().unwrap();
    assert_eq!(
        drift.anchor,
        format!("code://{PAYMENTS}/src/refund.rs#RefundService.check_window@{COMMIT}")
    );
    assert_eq!(
        (drift.drift, drift.basis, drift.head, drift.line),
        (DriftState::Unresolved, DriftBasis::Symbol, None, 13)
    );
    let LinkEnd::Loc(Loc::Code(code)) = &anchor.to else {
        panic!()
    };
    assert_eq!(code.commit, Oid::from_hex(COMMIT).unwrap());
    assert!(anchor.text.is_none(), "concise");
    // Detailed: the source line that states the link.
    let detailed = vault::links(&catalog.conn, &t.root, &note(PLAN), true, false, true).unwrap();
    assert!(
        detailed
            .iter()
            .all(|l| l.text.as_deref().is_some_and(|t| t.starts_with("- ")))
    );
    assert_eq!(
        detailed[3].text.as_deref(),
        Some("- follows [[Ledger Migration]]")
    );

    // A relation whose target names no note is not an edge.
    let priya = edges(&links(note(PRIYA), true, false));
    assert_eq!(
        priya,
        [
            format!("1 relation src {PRIYA}:4 -> {SYNC}"),
            format!("1 relation works_on {PRIYA}:7 -> {MIGRATION}")
        ]
    );
    // Into a source: every line that cites it, and every line whose author read it.
    let into_thread = edges(&links(note(THREAD), false, true));
    assert_eq!(
        into_thread,
        [
            format!("1 relation src {MIGRATION}:13 -> {THREAD}"),
            format!("1 relation src {REVIEW}:13 -> {THREAD}")
        ]
    );

    for (subject, code) in [
        (note("No such note"), "not_found"),
        (
            LinkSubject::Note {
                vault: None,
                note: WINDOW.into(),
                line_id: Some("000000000000".into()),
            },
            "not_found",
        ),
    ] {
        let err = vault::links(&catalog.conn, &t.root, &subject, true, true, false).unwrap_err();
        assert_eq!(err.code(), code);
    }
}

#[test]
fn links_into_code() {
    let tmp = tempfile::tempdir().unwrap();
    let (t, catalog) = indexed_fixture(&tmp.path().join("root"));
    let into = |path: Option<&str>, symbol: Option<&str>| {
        let subject = LinkSubject::Code {
            repo: PAYMENTS.into(),
            path: path.map(str::to_string),
            symbol: symbol.map(str::to_string),
        };
        edges(&vault::links(&catalog.conn, &t.root, &subject, true, true, false).unwrap())
    };
    let whole = into(None, None);
    assert_eq!(whole.len(), 12, "{whole:#?}");
    assert_eq!(
        whole[0],
        format!("1 anchor {WINDOW}:13 -> {PAYMENTS}/src/refund.rs#RefundService.check_window")
    );
    // The author of the migration note was served the commit and one symbol.
    assert!(whole.contains(&format!("1 evidence {MIGRATION}:12 -> {PAYMENTS}@")));
    assert!(whole.contains(&format!(
        "1 evidence {MIGRATION}:14 -> {PAYMENTS}/src/refund.rs#RefundService.issue"
    )));
    // An anchor whose commit is not known in full has no location, only its repository.
    assert!(whole.contains(&format!("1 anchor {PLATFORM}:27 -> {PAYMENTS}")));
    assert_eq!(
        into(Some("src/refund.rs"), None),
        [
            format!("1 anchor {WINDOW}:13 -> {PAYMENTS}/src/refund.rs#RefundService.check_window"),
            format!("1 evidence {MIGRATION}:12 -> {PAYMENTS}/src/refund.rs#RefundService.issue"),
            format!("1 evidence {MIGRATION}:13 -> {PAYMENTS}/src/refund.rs#RefundService.issue"),
            format!("1 evidence {MIGRATION}:14 -> {PAYMENTS}/src/refund.rs#RefundService.issue"),
            format!("1 anchor {PLATFORM}:18 -> {PAYMENTS}/src/refund.rs#RefundService.issue"),
        ]
    );
    assert_eq!(
        into(Some("src/refund.rs"), Some("RefundService.check_window")),
        [format!(
            "1 anchor {WINDOW}:13 -> {PAYMENTS}/src/refund.rs#RefundService.check_window"
        )]
    );
    assert_eq!(into(Some("src"), None).len(), 6);
    assert_eq!(
        into(Some("src/retry.rs"), None),
        [format!(
            "1 anchor {PLATFORM}:19 -> {PAYMENTS}/src/retry.rs#L12-L40"
        )]
    );
    assert_eq!(into(Some("docs"), None), Vec::<String>::new());
    // Code has no links out in the vault tables.
    let subject = LinkSubject::Code {
        repo: PAYMENTS.into(),
        path: None,
        symbol: None,
    };
    assert!(
        vault::links(&catalog.conn, &t.root, &subject, true, false, false)
            .unwrap()
            .is_empty()
    );
}

/// The planted chain: a plan written after reading a project note, written after
/// reading a decision note, written after reading two sources.
#[test]
fn a_chain_of_notes_three_hops_deep_is_walked() {
    let tmp = tempfile::tempdir().unwrap();
    let (t, catalog) = indexed_fixture(&tmp.path().join("root"));
    let plan = LinkSubject::Note {
        vault: None,
        note: PLAN.into(),
        line_id: None,
    };
    let walk = |depth: u32, kinds: &[LinkKind]| {
        edges(
            &vault::links_walk(
                &catalog.conn,
                &t.root,
                &plan,
                true,
                false,
                kinds,
                depth,
                false,
            )
            .unwrap(),
        )
    };
    let evidence = walk(3, &[LinkKind::Evidence]);
    assert_eq!(
        evidence,
        [
            // Hop 1: the plan's author read the migration note.
            format!("1 evidence {PLAN}:12 -> {MIGRATION}"),
            // Hop 2: its author read the decision note, a commit and a symbol.
            format!("2 evidence {MIGRATION}:12 -> {WINDOW}"),
            format!("2 evidence {MIGRATION}:12 -> {PAYMENTS}@"),
            format!("2 evidence {MIGRATION}:12 -> {PAYMENTS}/src/refund.rs#RefundService.issue"),
            format!("2 evidence {MIGRATION}:13 -> {WINDOW}"),
            format!("2 evidence {MIGRATION}:13 -> {PAYMENTS}@"),
            format!("2 evidence {MIGRATION}:13 -> {PAYMENTS}/src/refund.rs#RefundService.issue"),
            format!("2 evidence {MIGRATION}:14 -> {WINDOW}"),
            format!("2 evidence {MIGRATION}:14 -> {PAYMENTS}@"),
            format!("2 evidence {MIGRATION}:14 -> {PAYMENTS}/src/refund.rs#RefundService.issue"),
            // Hop 3: the authors of the decision note read the sources, and for the
            // later line the two notes above.
            format!("3 evidence {WINDOW}:12 -> {HANDBOOK}"),
            format!("3 evidence {WINDOW}:12 -> {SYNC}"),
            format!("3 evidence {WINDOW}:13 -> {HANDBOOK}"),
            format!("3 evidence {WINDOW}:13 -> {SYNC}"),
            format!("3 evidence {WINDOW}:14 -> {WINDOW}"),
            format!("3 evidence {WINDOW}:14 -> {MIGRATION}"),
        ]
    );
    assert_eq!(walk(1, &[LinkKind::Evidence]), evidence[..1]);
    assert_eq!(walk(2, &[LinkKind::Evidence]), evidence[..10]);
    assert_eq!(
        walk(9, &[LinkKind::Evidence]),
        walk(5, &[LinkKind::Evidence]),
        "depth is capped at 5"
    );
    // Every kind: depth 1 is what `links` returns, and each link is reported once.
    let all = vault::links_walk(&catalog.conn, &t.root, &plan, true, true, &[], 5, false).unwrap();
    let one = vault::links(&catalog.conn, &t.root, &plan, true, true, false).unwrap();
    assert_eq!(
        all.iter()
            .filter(|l| l.depth == 1)
            .cloned()
            .collect::<Vec<_>>(),
        one
    );
    let mut seen = std::collections::BTreeSet::new();
    for link in &all {
        let mut same = link.clone();
        same.depth = 0;
        assert!(
            seen.insert(serde_json::to_string(&same).unwrap()),
            "twice: {link:?}"
        );
    }
    assert!(
        all.windows(2).all(|w| w[0].depth <= w[1].depth),
        "depth first in the order"
    );
    // The whole vault hangs together: every derived note is reached.
    let reached: std::collections::BTreeSet<String> = all
        .iter()
        .flat_map(|l| [&l.from, &l.to])
        .filter_map(|end| match end {
            LinkEnd::Loc(Loc::Note(n)) => Some(n.note.clone()),
            _ => None,
        })
        .collect();
    assert_eq!(reached.len(), 12);

    // Counted instead of listed.
    let groups = |by: &str| -> Vec<(String, u64)> {
        let links =
            vault::links_walk(&catalog.conn, &t.root, &plan, true, false, &[], 2, false).unwrap();
        vault::link_groups(&catalog.conn, &links, by)
            .unwrap()
            .into_iter()
            .map(|g| (g.key, g.count))
            .collect()
    };
    // Depth 1: one evidence edge and three relations. Depth 2: nine and six.
    assert_eq!(
        groups("kind"),
        [("evidence".to_string(), 10), ("relation".to_string(), 9)]
    );
    assert_eq!(
        groups("author"),
        [
            ("research-bot@565b99a4".to_string(), 13),
            // Relation lines are not observation lines and have no author.
            (String::new(), 3),
            ("claude-code@d27ebabf".to_string(), 3),
        ]
    );
    assert_eq!(
        groups("repo"),
        [(String::new(), 13), (PAYMENTS.to_string(), 6)]
    );
    assert_eq!(groups("drift"), [(String::new(), 19)]);
    assert_eq!(groups("tier"), [(String::new(), 19)]);
    let err = vault::link_groups(&catalog.conn, &[], "path").unwrap_err();
    assert_eq!(err.code(), "invalid_argument");
}

// ---------------------------------------------------------------------------
// Drift against a real repository
// ---------------------------------------------------------------------------

const REPO: &str = "example.test/acme/payments";

/// A stand-in for `syntax::extract`: in a `.rs` file every line `fn name() {` opens a
/// symbol that runs to the next line that is `}`. A file that starts with `// odd`
/// fails to parse, and any other file has no parser.
fn fake_extract(path: &str, bytes: &[u8]) -> Extracted {
    let mut out = Extracted {
        lang: None,
        parse: ParseStatus::None,
        syms: Vec::new(),
        refs: Vec::new(),
        deps: Vec::new(),
        apis: Vec::new(),
    };
    if !path.ends_with(".rs") {
        return out;
    }
    out.lang = Some("rust");
    if bytes.starts_with(b"// odd") {
        out.parse = ParseStatus::Failed;
        return out;
    }
    out.parse = ParseStatus::Ok;
    let text = String::from_utf8_lossy(bytes);
    let mut offset = 0u32;
    let mut open: Option<(String, u32, u32)> = None;
    for (i, line) in text.split_inclusive('\n').enumerate() {
        let line_no = i as u32 + 1;
        if let Some(name) = line.strip_prefix("fn ").and_then(|l| l.split('(').next()) {
            open = Some((name.to_string(), offset, line_no));
        }
        offset += line.len() as u32;
        if line.trim_end() == "}"
            && let Some((name, start, start_line)) = open.take()
        {
            out.syms.push(Sym {
                parent: None,
                kind: "function".into(),
                qname: name.clone(),
                name,
                start_line,
                end_line: line_no,
                start_byte: start,
                end_byte: offset,
                signature: None,
                doc: None,
            });
        }
    }
    out
}

/// Runs the vault pass with the stand-in parser, as the indexer runs it with the real
/// one: inside one catalog transaction.
fn index_with_fake(root: &Root) -> VaultStats {
    let lease = exograph::store::testkit::wait_for_lease(root);
    let mut catalog = Catalog::open_rw(root).unwrap();
    let tx = begin_write(&mut catalog.conn).unwrap();
    let stats = vault::index_vault_with(&tx, root, &fake_extract).unwrap();
    set_vault_stats(&tx, &stats).unwrap();
    tx.commit().unwrap();
    drop(lease);
    stats
}

#[test]
fn drift_is_computed_against_the_default_head() {
    let tmp = tempfile::tempdir().unwrap();
    let mut repo = TestRepo::init(tmp.path().join("upstream"));
    repo.write(
        "src/price.rs",
        "fn stable() {\n    1\n}\n\nfn changing() {\n    2\n}\n\nfn removed() {\n    3\n}\n",
    );
    repo.write("src/odd.rs", "// odd one\nfn inside() {\n}\n");
    repo.write(
        "src/same-odd.rs",
        "// odd and never edited\nfn inside() {\n}\n",
    );
    repo.write("docs/notes.txt", "one\ntwo\nthree\nfour\n");
    repo.write("docs/my file.txt", "spaces in a path\n");
    repo.write("unchanged.txt", "the same for ever\n");
    repo.write("gone.rs", "fn lost() {\n}\n");
    let pinned = repo.commit("First");
    repo.write("src/price.rs", "// a new first line\nfn stable() {\n    1\n}\n\nfn changing() {\n    20\n}\n\nfn added() {\n}\n");
    repo.write("src/odd.rs", "// odd two\nfn inside() {\n}\n");
    repo.write("docs/notes.txt", "one\ntwo\nthree\nFOUR\n");
    repo.write("new.txt", "added later\n");
    repo.remove("gone.rs");
    let head = repo.commit("Second");

    let t = TestRoot::new(tmp.path().join("root"), &[(REPO, &repo)]);
    let anchors: Vec<(String, &str, &str)> = vec![
        // (what follows code://<repo>, drift, basis)
        (format!("/unchanged.txt@{pinned}"), "none", "blob"),
        (format!("/docs/my%20file.txt@{pinned}"), "none", "blob"),
        (format!("/docs/notes.txt@{pinned}"), "changed", "blob"),
        (format!("/gone.rs@{pinned}"), "gone", "blob"),
        (format!("/never.txt@{pinned}"), "gone", "blob"),
        (format!("/new.txt@{pinned}"), "changed", "blob"),
        (format!("/docs@{pinned}"), "gone", "blob"),
        // Lines: the span's text, whatever happened to the rest of the file.
        (format!("/docs/notes.txt#L1-L3@{pinned}"), "none", "lines"),
        (
            format!("/docs/notes.txt#L3-L4@{pinned}"),
            "changed",
            "lines",
        ),
        (format!("/docs/notes.txt#L4@{pinned}"), "changed", "lines"),
        (format!("/docs/notes.txt#L9-L12@{pinned}"), "none", "lines"),
        (format!("/unchanged.txt#L1@{pinned}"), "none", "lines"),
        (format!("/gone.rs#L1-L2@{pinned}"), "gone", "lines"),
        // Symbols: the symbol's own bytes, wherever it moved to.
        (format!("/src/price.rs#stable@{pinned}"), "none", "symbol"),
        (
            format!("/src/price.rs#changing@{pinned}"),
            "changed",
            "symbol",
        ),
        (format!("/src/price.rs#removed@{pinned}"), "gone", "symbol"),
        (format!("/src/price.rs#never@{pinned}"), "gone", "symbol"),
        (format!("/src/price.rs#added@{pinned}"), "changed", "symbol"),
        (format!("/gone.rs#lost@{pinned}"), "gone", "symbol"),
        // A version that cannot be parsed, or has no parser: the whole file.
        (format!("/src/odd.rs#inside@{pinned}"), "changed", "blob"),
        (format!("/src/same-odd.rs#inside@{pinned}"), "none", "blob"),
        (
            format!("/docs/notes.txt#heading@{pinned}"),
            "changed",
            "blob",
        ),
        (format!("/unchanged.txt#heading@{pinned}"), "none", "blob"),
        // A whole commit: its tree against the head's.
        (format!("@{pinned}"), "changed", "blob"),
        (format!("@{head}"), "none", "blob"),
        // At the head itself nothing has drifted.
        (format!("/src/price.rs#changing@{head}"), "none", "symbol"),
        (format!("/docs/notes.txt#L4@{head}"), "none", "lines"),
        // An abbreviated commit is resolved in the mirror.
        (
            format!("/unchanged.txt@{}", &pinned.to_hex()[..10]),
            "none",
            "blob",
        ),
        // A commit the mirror does not hold.
        (
            format!("/unchanged.txt@{}", "ab".repeat(20)),
            "unresolved",
            "blob",
        ),
        (
            format!("/src/price.rs#stable@{}", "abcdef0"),
            "unresolved",
            "symbol",
        ),
    ];
    let mut note = String::from("# Drift\n\n");
    for (rest, _, _) in &anchors {
        note.push_str(&format!(
            "- [fact] See code://{REPO}{rest} #stated (2026-01-01)\n"
        ));
    }
    note.push_str(&format!(
        "- [fact] Elsewhere code://example.test/acme/unknown/a.rs#f@{pinned} #stated\n"
    ));
    t.write_note("drift.md", &note);

    let lease = t.lease();
    let report = sync_all(&t.root, &lease, &SyncOptions::default()).unwrap();
    assert!(report.ok(), "{report:#?}");
    drop(lease);
    // The sync itself used the real parser (`syntax::extract`). It agrees with the
    // stand-in on every anchor but the two the stand-in pretends it cannot parse: the
    // real parser reads those files, and `inside` is the same in both versions.
    {
        let catalog = Catalog::open_ro(&t.root).unwrap();
        let real = rows(
            &catalog.conn,
            "SELECT l.line, l.drift, l.basis FROM link l ORDER BY l.line",
        );
        for (i, (rest, drift, basis)) in anchors.iter().enumerate() {
            let expected = if rest.contains("odd.rs#inside") {
                ("none", "symbol")
            } else {
                (*drift, *basis)
            };
            assert_eq!(
                real[i],
                format!("{}|{}|{}", i + 3, expected.0, expected.1),
                "with the real parser: code://{REPO}{rest}"
            );
        }
    }
    let stats = index_with_fake(&t.root);
    let catalog = Catalog::open_ro(&t.root).unwrap();
    let got = rows(
        &catalog.conn,
        "SELECT l.line, l.drift, l.basis, l.drift_head, l.repo_id IS NOT NULL FROM link l ORDER BY l.line",
    );
    for (i, (rest, drift, basis)) in anchors.iter().enumerate() {
        assert_eq!(
            got[i],
            format!("{}|{drift}|{basis}|{head}|1", i + 3),
            "code://{REPO}{rest}"
        );
    }
    // A repository that is not configured: no row to point at, and no head.
    assert_eq!(
        got[anchors.len()],
        format!("{}|unresolved|symbol|-|0", anchors.len() + 3)
    );
    let drifted = anchors.iter().filter(|a| a.1 != "none").count() as u64 + 1;
    assert_eq!(stats.drifted, drifted);
    assert_eq!(vault_stats(&catalog.conn).unwrap().drifted, drifted);
    // The pinned commit is stored in full, also when it was written short.
    let short_line = anchors
        .iter()
        .position(|a| a.0.len() < 40 && a.1 == "none")
        .unwrap()
        + 3;
    assert_eq!(
        rows(
            &catalog.conn,
            &format!("SELECT commit_oid FROM link WHERE line = {short_line}")
        ),
        [pinned.to_hex()]
    );

    // One anchor at a time gives the same answers, and `read` lists what drifted.
    for (i, (rest, drift, basis)) in anchors.iter().enumerate() {
        let raw = format!("code://{REPO}{rest}");
        let anchor = vault::parse_anchor(&raw, &[REPO]).unwrap();
        let one = vault::drift_with(&t.root, &anchor, i as u32 + 3, &fake_extract).unwrap();
        assert_eq!(
            (
                one.anchor.as_str(),
                one.line,
                one.drift.as_str(),
                one.basis.as_str(),
                one.head
            ),
            (raw.as_str(), i as u32 + 3, *drift, *basis, Some(head)),
        );
    }
    let read = vault::read(&catalog.conn, &t.root, "drift.md", None, 400, false).unwrap();
    assert_eq!(read.drift.as_ref().unwrap().len() as u64, drifted);
    assert!(
        read.drift
            .unwrap()
            .iter()
            .all(|d| d.drift != DriftState::None)
    );
    // `drift` without an extractor of the caller's uses the real parser: the symbol
    // moved down a line and its bytes are the same.
    let anchor = vault::parse_anchor(
        &format!("code://{REPO}/src/price.rs#stable@{pinned}"),
        &[REPO],
    )
    .unwrap();
    let plain = vault::drift(&t.root, &anchor, 1).unwrap();
    assert_eq!(
        (plain.drift, plain.basis),
        (DriftState::None, DriftBasis::Symbol)
    );
    // Reverse lookups see the anchors by path and span.
    let citing = |path: &str, lines| {
        vault::notes_citing(&catalog.conn, REPO, path, lines)
            .unwrap()
            .len()
    };
    assert_eq!(citing("docs/notes.txt", None), 7);
    assert_eq!(
        citing("docs/notes.txt", Some([1, 2])),
        3,
        "the file, L1-L3 and the symbol"
    );
    assert_eq!(citing("", None), anchors.len());
    let first = dump(&t.root);
    drop(catalog);

    // The repository moves: what was unchanged is edited, and the head is another commit.
    repo.write("unchanged.txt", "edited after all\n");
    let moved = repo.commit("Third");
    let lease = t.lease();
    assert!(
        sync_all(&t.root, &lease, &SyncOptions::default())
            .unwrap()
            .ok()
    );
    drop(lease);
    index_with_fake(&t.root);
    let catalog = Catalog::open_ro(&t.root).unwrap();
    assert_eq!(
        rows(
            &catalog.conn,
            "SELECT drift, basis, drift_head FROM link WHERE line IN (3, 14) ORDER BY line"
        ),
        [
            format!("changed|blob|{moved}"),
            format!("changed|lines|{moved}")
        ]
    );
    assert_eq!(
        rows(&catalog.conn, "SELECT drift FROM link WHERE line = 27"),
        ["changed"],
        "the commit that was the head is behind it now"
    );
    let followed = dump(&t.root);
    assert_ne!(followed, first);
    drop(catalog);

    // Delete the index, build it again from the mirror: the same rows.
    std::fs::remove_dir_all(t.root.index_dir()).unwrap();
    let lease = t.lease();
    let options = SyncOptions {
        fetch: false,
        repo: None,
    };
    assert!(sync_all(&t.root, &lease, &options).unwrap().ok());
    drop(lease);
    index_with_fake(&t.root);
    assert_eq!(dump(&t.root), followed);
}

// ---------------------------------------------------------------------------
// Scale
// ---------------------------------------------------------------------------

/// A synthetic vault of `notes` notes: one source for every nine derived notes, each
/// derived note with 12 observation lines, links to other notes and an anchor.
fn write_synthetic_vault(root: &Root, notes: usize) -> BTreeMap<&'static str, usize> {
    let vault = root.vault_dir();
    let mut counts = BTreeMap::new();
    let topics = [
        "pricing",
        "ledger",
        "refunds",
        "retries",
        "settlement",
        "fraud",
        "payouts",
    ];
    for n in 0..notes {
        let topic = topics[n % topics.len()];
        let (dir, text) = if n % 10 == 0 {
            let mut text =
                format!("---\ntitle: Meeting {n}\ntype: meeting\n---\n# Meeting {n}\n\n");
            for m in 1..=40 {
                text.push_str(&format!(
                    "m{m} Speaker {}: we talked about {topic} item {m} of meeting {n}.\n",
                    m % 4
                ));
            }
            *counts.entry("sources").or_default() += 1;
            (format!("sources/meetings/{:03}", n / 100), text)
        } else {
            let source = n - n % 10;
            let mut text = format!(
                "---\ntitle: Note {n}\ntype: project\nauthor: claude\ntags: [{topic}, synthetic]\n---\n# Note {n}\n\nProse about {topic} that mentions [[Note {}]].\n\n## Observations\n\n",
                (n + 7) % notes
            );
            for line in 0..12 {
                text.push_str(&format!(
                    "- [{}] Observation {line} of note {n} about {topic} code://{REPO}/src/{topic}.rs#L{}-L{}@{COMMIT} #{} (by:claude 2026-{:02}-{:02}) src:[[Meeting {source}]] @m{} (2026-{:02}-{:02})\n",
                    ["fact", "decision", "status", "risk"][line % 4],
                    line + 1,
                    line + 9,
                    ["stated", "inferred", "hunch"][line % 3],
                    n % 12 + 1,
                    line % 28 + 1,
                    line + 1,
                    n % 12 + 1,
                    line % 28 + 1,
                ));
            }
            text.push_str(&format!(
                "\n## Relations\n\n- relates_to [[Note {}]]\n- part_of [[Note {}]]\n",
                (n + 1) % notes,
                (n + 13) % notes
            ));
            *counts.entry("derived").or_default() += 1;
            *counts.entry("lines").or_default() += 12;
            (format!("notes/{topic}/{:03}", n / 100), text)
        };
        let dir = vault.join(dir);
        std::fs::create_dir_all(&dir).unwrap();
        std::fs::write(dir.join(format!("note-{n}.md")), text).unwrap();
    }
    counts
}

/// Not run by default: `cargo test --release --test vault measure -- --ignored --nocapture`
/// prints how long a vault pass and a few queries take on 3,000 notes.
#[test]
#[ignore = "a measurement, not a check"]
fn measure_a_synthetic_vault() {
    let tmp = tempfile::tempdir().unwrap();
    let t = empty_root(&tmp.path().join("root"));
    let started = std::time::Instant::now();
    let counts = write_synthetic_vault(&t.vault(), 3000);
    println!("wrote {counts:?} in {:?}", started.elapsed());
    let bytes: usize = files_under(&t.vault().vault_dir())
        .values()
        .map(Vec::len)
        .sum();
    println!("vault text: {bytes} bytes");

    let lease = t.lease();
    for pass in 1..=8 {
        let started = std::time::Instant::now();
        let stats = sync_vault(&t.root, &lease).unwrap();
        println!("vault pass {pass}: {:?} for {stats:?}", started.elapsed());
        assert_eq!(stats.notes, 3000);
        assert_eq!(stats.lines as usize, counts["lines"]);
    }
    println!(
        "catalog: {} bytes",
        std::fs::metadata(t.root.catalog_path()).unwrap().len()
    );
    let catalog = Catalog::open_ro(&t.root).unwrap();
    let timed = |label: &str, run: &dyn Fn() -> usize| {
        let started = std::time::Instant::now();
        let n = run();
        println!("{label}: {n} results in {:?}", started.elapsed());
    };
    timed("search words 'settlement item' limit 20", &|| {
        vault::search(
            &catalog.conn,
            &t.root,
            &NoteQuery {
                limit: 20,
                ..words("settlement item")
            },
        )
        .unwrap()
        .len()
    });
    timed("search words 'observation 1234' detailed limit 20", &|| {
        vault::search(
            &catalog.conn,
            &t.root,
            &NoteQuery {
                limit: 20,
                detailed: true,
                ..words("observation 1234")
            },
        )
        .unwrap()
        .len()
    });
    timed("search literal (every note is read) limit 20", &|| {
        vault::search(
            &catalog.conn,
            &t.root,
            &NoteQuery {
                limit: 20,
                ..literal("Observation 7 of note 2999")
            },
        )
        .unwrap()
        .len()
    });
    timed("search regex with kind and author filters", &|| {
        let author = AuthorFilter {
            agent: Some("claude".into()),
            ..Default::default()
        };
        vault::search(
            &catalog.conn,
            &t.root,
            &NoteQuery {
                kinds: vec!["risk".into()],
                author: Some(author),
                ..regex(r"note 29\d\d about fraud")
            },
        )
        .unwrap()
        .len()
    });
    timed("read one note, detailed", &|| {
        vault::read(&catalog.conn, &t.root, "Note 1501", None, 400, true)
            .unwrap()
            .lines
            .unwrap()
            .len()
    });
    timed("notes_citing a file", &|| {
        vault::notes_citing(&catalog.conn, REPO, "src/ledger.rs", None)
            .unwrap()
            .len()
    });
    timed("links of a note, both directions", &|| {
        let subject = LinkSubject::Note {
            vault: None,
            note: "Note 1501".into(),
            line_id: None,
        };
        vault::links(&catalog.conn, &t.root, &subject, true, true, false)
            .unwrap()
            .len()
    });
    timed("links walk, depth 3", &|| {
        let subject = LinkSubject::Note {
            vault: None,
            note: "Note 1501".into(),
            line_id: None,
        };
        vault::links_walk(&catalog.conn, &t.root, &subject, true, true, &[], 3, false)
            .unwrap()
            .len()
    });
    let started = std::time::Instant::now();
    let result = vault::append(
        &t.root,
        &vault::Writer {
            caller: vault_fixture::caller(&t.root, Some("claude-code")),
            session: "abababababab",
            session_started: time("2026-12-01T00:00:00Z"),
            seq: 1,
            client: None,
            now: time("2026-12-01T00:00:01Z"),
            today: date("2026-12-01"),
        },
        &serde_json::from_value(serde_json::json!({
            "note": "notes/new.md", "title": "New",
            "observations": [{ "category": "fact", "text": "measured", "provenance": "stated",
                "sources": [{ "title": "Meeting 2990", "at": "m3" }] }]
        }))
        .unwrap(),
        &Default::default(),
        false,
    )
    .unwrap();
    println!(
        "append with one source to resolve: {:?} ({})",
        started.elapsed(),
        result.write_id
    );
}
