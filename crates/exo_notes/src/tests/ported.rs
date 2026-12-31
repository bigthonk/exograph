//! The reference's tests of its vault index and queries (`tests/vault.rs`), on the
//! same fixture vault, with the values those tests expect.

use exo_access::Reach;
use exo_hash::note_checksum;
use exo_text::plan::{Pattern, SearchMode};

use crate::build::World;
use crate::error::Error;
use crate::gate::{Gate, NoteLoc, Snapshot};
use crate::lines::{AuthorFilter, LineFilter, observations, supersession_chain};
use crate::links::{LinkSubject, link_groups, links, links_walk};
use crate::out::{Hit, Link, LinkEnd, LinkKind};
use crate::read::read;
use crate::rows::Tables;
use crate::search::{NoteQuery, search, search_groups, search_partial};
use crate::tests::kit::{COMMIT, PAYMENTS, VAULT, fixture_config, fixture_file, fixture_world};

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

fn o(s: &Option<String>) -> String {
    match s {
        Some(s) => s.clone(),
        None => "-".to_string(),
    }
}

fn tables(name: &str) -> Tables {
    let config = fixture_config();
    let mut world = fixture_world(&config, name);
    world.tables().unwrap()
}

fn obs_rows(t: &Tables, note: &str) -> Vec<String> {
    let mut out = Vec::new();
    for x in &t.obs {
        if t.notes[x.note as usize].path != note {
            continue;
        }
        out.push(format!(
            "{}|{}|{}|{}|{}|{}|{}|{}|{}",
            x.line,
            x.category,
            match x.provenance {
                Some(p) => p.as_str().to_string(),
                None => "-".to_string(),
            },
            x.author_id,
            o(&x.by_date),
            o(&x.obs_date),
            o(&x.valid_from),
            o(&x.valid_to),
            o(&x.write_id)
        ));
    }
    out
}

fn rel_rows(t: &Tables, note: &str) -> Vec<String> {
    let mut out = Vec::new();
    for x in &t.rels {
        if t.notes[x.note as usize].path != note {
            continue;
        }
        out.push(format!(
            "{}|{}|{}|{}|{}|{}|{}",
            x.line,
            x.ord,
            x.type_,
            x.target,
            match x.to_note {
                Some(n) => t.notes[n as usize].path.clone(),
                None => "-".to_string(),
            },
            o(&x.to_line_id),
            o(&x.at)
        ));
    }
    out
}

// `the_fixture_indexes_to_the_expected_counts`
#[test]
fn the_fixture_indexes_to_the_expected_counts() {
    let config = fixture_config();
    let mut world = fixture_world(&config, "counts");
    let t = world.tables().unwrap();
    let mut rows = Vec::new();
    for n in &t.notes {
        assert_eq!(n.vault, VAULT);
        rows.push(format!(
            "{}|{}|{}|{}|{}|{}",
            n.path,
            n.title,
            o(&n.type_),
            n.layer.as_str(),
            o(&n.author),
            n.lines
        ));
    }
    assert_eq!(
        rows,
        [
            "decisions/refund-window.md|Refund window|decision|derived|claude-code|18",
            "decisions/retry-policy.md|Retry policy|decision|derived|alex|15",
            "people/priya-nair.md|Priya Nair|-|derived|-|8",
            "people/sam-field.md|Sam Field|person|derived|claude|24",
            "projects/ledger-migration.md|Ledger Migration|project|derived|research-bot|19",
            "projects/payments-platform.md|Payments Platform|project|derived|claude|39",
            "projects/q1-plan.md|Q1 plan|note|derived|claude-code|16",
            "reviews/2026-12-review.md|Review 2026-12|review|derived|alex|14",
            "sources/chats/ledger-thread-2026-10-02.md|Ledger thread 2026-10-02|-|source|-|8",
            "sources/docs/refund-policy.md|Refund policy handbook|document|source|-|9",
            "sources/meetings/payments-sync-2026-09-14.md|Payments sync 2026-09-14|meeting|source|-|13",
            "sources/meetings/pricing-review-2026-11-28.md|Pricing review 2026-11-28|meeting|source|-|10",
        ]
    );
    assert_eq!(
        exo_hash::checksum_to_string(&t.notes[0].checksum),
        note_checksum(fixture_file(WINDOW).as_bytes())
    );
    // The reference's VaultStats and IndexReport: 12 notes, 28 lines, 4 defects, 7
    // anchors (all of them drifted there: the repository was never fetched), one
    // rejected author record, one ignored write.
    assert_eq!(t.vaults.len(), 1);
    assert_eq!(
        (t.vaults[0].rejected_authors, t.vaults[0].ignored_writes),
        (1, 1)
    );
    let index = world.index().unwrap();
    let docs = world.documents();
    let snapshot = Snapshot::bind(index, &docs, &config.repo_id_refs());
    let reach = alex(&config);
    let counts = Gate::new(&snapshot, &reach).counts();
    assert_eq!(
        (
            counts.notes,
            counts.lines,
            counts.defects,
            counts.anchors,
            counts.rejected_authors,
            counts.oversize,
            counts.unreadable
        ),
        (12, 28, 4, 7, 1, 0, 0)
    );
}

fn alex(config: &exo_write::Config) -> Reach {
    let caller = exo_access::caller_from_flags(&config.org, "person:alex", None).unwrap();
    exo_access::reach(&config.org, &caller.chain).unwrap()
}

// `authors_are_records_or_implicit`
#[test]
fn authors_are_records_or_implicit() {
    let t = tables("authors");
    let mut rows = Vec::new();
    for a in &t.authors {
        assert_eq!(a.shadow, 0, "no two authors of the fixture share an id");
        let agent = match a.actor.split_once(':') {
            Some((_, name)) => name,
            None => a.actor.as_str(),
        };
        rows.push(format!(
            "{agent}|{}|{}|{}|{}|{}|{}|{}",
            a.id,
            a.kind.as_str(),
            o(&a.model),
            match a.model_trust {
                Some(t) => t.as_str(),
                None => "-",
            },
            o(&a.harness),
            match a.harness_trust {
                Some(t) => t.as_str(),
                None => "-",
            },
            a.origin.as_str()
        ));
    }
    rows.sort();
    assert_eq!(
        rows,
        [
            "alex|21087dc5|human|-|-|-|-|record",
            "alex|2911fed2|human|-|-|-|-|implicit",
            "claude-code|5d4553b9|ai|anthropic/claude-fable-5-2|client-reported|claude-code 2.1.332|client-reported|record",
            "claude-code|6458147d|ai|-|-|-|-|implicit",
            "claude-code|d27ebabf|ai|anthropic/claude-fable-5-2|client-reported|claude-code 2.2.0|client-reported|record",
            "claude|ec58aee9|ai|-|-|-|-|implicit",
            "research-bot|565b99a4|ai|example/research-1|configured|research-harness|configured|record",
            "research-bot|e8541eef|ai|-|-|-|-|implicit",
            "unknown|b0bf8349|unknown|-|-|-|-|implicit",
        ]
    );
    let mut implicit = Vec::new();
    for a in &t.authors {
        if a.origin.as_str() == "implicit" {
            implicit.push(format!("{}|{}|{}", a.actor, a.chain, a.owners));
        }
    }
    implicit.sort();
    assert_eq!(
        implicit,
        [
            "agent:claude-code|agent:claude-code|",
            "agent:claude|agent:claude|",
            "agent:research-bot|agent:research-bot|",
            "agent:unknown|agent:unknown|",
            "person:alex|person:alex|",
        ]
    );
}

// `observation_rows`
#[test]
fn observation_rows() {
    let t = tables("obs");
    assert_eq!(
        obs_rows(&t, WINDOW),
        [
            "12|decision|stated|5d4553b9|2026-09-15|2026-09-14|2026-09-14|2027-01-01|a1a1a1a1a1a1.1",
            "13|rule|inferred|5d4553b9|2026-09-15|2026-09-15|2026-09-15|-|a1a1a1a1a1a1.1",
            "14|supersedes|stated|d27ebabf|2026-11-29|2026-11-28|2027-01-01|-|c3c3c3c3c3c3.2",
        ]
    );
    assert_eq!(
        obs_rows(&t, RETRY),
        [
            "10|decision|stated|2911fed2|2026-03-02|2026-03-02|2026-03-02|2026-09-14|-",
            "11|superseded|stated|2911fed2|2026-09-14|2026-09-14|2026-09-14|-|-",
        ]
    );
    assert_eq!(
        obs_rows(&t, PRIYA),
        [
            "3|role|-|b0bf8349|-|-|-|-|-",
            "4|fact|stated|2911fed2|2026-09-14|2026-09-14|2026-09-14|-|-",
            "5|contact|-|b0bf8349|-|-|-|-|-",
        ]
    );
    assert_eq!(
        obs_rows(&t, SAM),
        [
            "15|role|stated|ec58aee9|2026-09-15|2026-09-14|2026-09-14|-|-",
            "16|preference|hunch|ec58aee9|-|2026-09|2026-09-01|-|-",
            "17|fact|inferred|ec58aee9|-|-|-|-|-",
        ]
    );
    let platform = obs_rows(&t, PLATFORM);
    assert_eq!(platform.len(), 10);
    assert_eq!(platform[3], "21|note|-|ec58aee9|2026-09-15|-|-|-|-");
    assert_eq!(
        platform[4],
        "22|status|stated|ec58aee9|2026-11-29|2026-07-27|2026-06-10|2026-07-27|-"
    );
}

// `writes_come_from_the_log_and_abandoned_ones_are_ignored`
#[test]
fn writes_come_from_the_log_and_abandoned_ones_are_ignored() {
    let t = tables("writes");
    let mut rows = Vec::new();
    for w in &t.writes {
        rows.push(format!(
            "{}|{}|{}|{}|{}",
            w.id, w.author_id, w.session, w.note_path, w.n_lines
        ));
    }
    assert_eq!(
        rows,
        [
            format!("a1a1a1a1a1a1.1|5d4553b9|a1a1a1a1a1a1|{WINDOW}|3"),
            format!("b2b2b2b2b2b2.1|565b99a4|b2b2b2b2b2b2|{MIGRATION}|5"),
            format!("c3c3c3c3c3c3.1|d27ebabf|c3c3c3c3c3c3|{PLAN}|2"),
            format!("c3c3c3c3c3c3.2|d27ebabf|c3c3c3c3c3c3|{WINDOW}|1"),
            format!("d4d4d4d4d4d4.1|21087dc5|d4d4d4d4d4d4|{REVIEW}|3"),
        ],
        "e5e5e5e5e5e5.1 was logged and never reached its note"
    );
    // 2026-09-15T09:30:00Z
    assert_eq!(t.writes[0].time, 1_789_464_600);
    let mut reads = Vec::new();
    for r in &t.reads {
        if r.write_id == "b2b2b2b2b2b2.1" {
            reads.push(format!(
                "{}|{}|{}|{}",
                r.ord,
                r.kind.as_str(),
                r.target,
                o(&r.note_vault)
            ));
        }
    }
    assert_eq!(
        reads,
        [
            format!("0|code|code://{PAYMENTS}/src/refund.rs#RefundService.issue@{COMMIT}|-"),
            format!("1|commit|code://{PAYMENTS}@{COMMIT}|-"),
            format!("2|note|{WINDOW}|{VAULT}"),
            "3|tool|links|-".to_string(),
            "4|tool|read|-".to_string(),
        ]
    );
    let pins: Vec<Option<String>> = t
        .reads
        .iter()
        .filter(|r| r.write_id == "b2b2b2b2b2b2.1")
        .map(|r| r.pin.clone())
        .collect();
    assert_eq!(pins[3].as_deref(), Some("1"));
    assert_eq!(pins[4].as_deref(), Some("3"));
    // The note as it was served: before the later write changed it.
    let later = t
        .reads
        .iter()
        .find(|r| r.write_id == "c3c3c3c3c3c3.2" && r.target == WINDOW)
        .unwrap();
    assert_eq!(pins[2], later.pin);
    assert_ne!(
        pins[2].as_deref(),
        Some(note_checksum(fixture_file(WINDOW).as_bytes()).as_str())
    );
}

// `pointer_rows`
#[test]
fn pointer_rows() {
    let t = tables("pointers");
    let decision = t
        .obs
        .iter()
        .find(|x| t.notes[x.note as usize].path == WINDOW && x.line == 12)
        .unwrap()
        .line_id
        .clone();
    assert_eq!(
        rel_rows(&t, WINDOW),
        [
            format!("12|0|src|Payments sync 2026-09-14|{SYNC}|-|m1"),
            format!("13|0|src|Refund policy handbook|{HANDBOOK}|-|p.7"),
            format!("14|0|supersedes|Refund window|{WINDOW}|{decision}|-"),
            format!("14|1|src|Pricing review 2026-11-28|{PRICING}|-|m4"),
            format!("18|0|applies_to|Payments Platform|{PLATFORM}|-|-"),
        ]
    );
    assert_eq!(
        rel_rows(&t, PRIYA),
        [
            format!("4|0|src|Payments sync 2026-09-14|{SYNC}|-|m6"),
            format!("7|0|works_on|Ledger Migration|{MIGRATION}|-|-"),
            "8|0|reports_to|Alex Moreau|-|-|-".to_string(),
        ]
    );
    let platform = rel_rows(&t, PLATFORM);
    assert_eq!(
        platform[0],
        format!("13|0|mentions|Ledger Migration|{MIGRATION}|-|-")
    );
    assert_eq!(
        platform[1],
        format!("14|0|mentions|Refund policy handbook|{HANDBOOK}|-|-")
    );
    assert!(platform.contains(&format!("19|0|src|Payments sync 2026-09-14|{SYNC}|-|m2")));
    assert!(platform.contains(&format!(
        "23|0|src|Pricing review 2026-11-28|{PRICING}|-|2026-11-28"
    )));
    assert!(platform.contains(&format!("24|0|src|Refund policy handbook|{HANDBOOK}|-|p.3")));
    assert_eq!(platform.len(), 10, "nothing from the fenced block");
    assert!(rel_rows(&t, MIGRATION).contains(&format!("14|1|src|{SYNC}|{SYNC}|-|m4")));
    let review = rel_rows(&t, REVIEW);
    assert_eq!(review.len(), 4);
    assert!(review[0].starts_with(&format!("12|0|endorses|Refund window|{WINDOW}|")));
    assert!(review[1].starts_with(&format!("13|0|contradicts|Ledger Migration|{MIGRATION}|")));
    assert!(review[3].starts_with(&format!("14|0|endorses|{PLAN}|{PLAN}|")));
}

// `anchor_rows`
#[test]
fn anchor_rows() {
    let t = tables("anchors");
    let mut rows = Vec::new();
    for l in &t.links {
        rows.push(format!(
            "{}|{}|{}|{}|{}|{}|{}",
            t.notes[l.note as usize].path,
            l.line,
            l.ord,
            l.repo,
            l.path,
            o(&l.fragment),
            l.commit
        ));
    }
    assert_eq!(
        rows,
        [
            format!("{WINDOW}|13|0|{PAYMENTS}|src/refund.rs|RefundService.check_window|{COMMIT}"),
            format!("{PLATFORM}|18|0|{PAYMENTS}|src/refund.rs|RefundService.issue|{COMMIT}"),
            format!("{PLATFORM}|19|0|{PAYMENTS}|src/retry.rs|L12-L40|{COMMIT}"),
            format!("{PLATFORM}|20|0|{PAYMENTS}|config/settlement jobs.toml|-|{COMMIT}"),
            format!("{PLATFORM}|21|0|{PAYMENTS}||-|{COMMIT}"),
            format!(
                "{PLATFORM}|26|0|example.test/acme/fraud|src/retry.rs|-|0123456789abcdef0123456789abcdef01234567"
            ),
            // The digits as written. (The reference stores them as bytes, padded
            // with a zero: `3c9d0e10`.)
            format!("{PLATFORM}|27|0|{PAYMENTS}|README.md|-|3c9d0e1"),
        ]
    );
}

// ---------------------------------------------------------------------------
// Queries
// ---------------------------------------------------------------------------

/// Runs `f` with a gate over the fixture for `person:alex`.
fn with_gate<T, F: FnOnce(&Gate<'_>) -> T>(name: &str, words: bool, f: F) -> T {
    let config = fixture_config();
    let mut world: World<'_> = fixture_world(&config, name);
    let index = world.index().unwrap();
    let docs = world.documents();
    let mut snapshot = Snapshot::bind(index, &docs, &config.repo_id_refs());
    if words {
        let w = snapshot.build_words();
        assert!(snapshot.set_words(w));
    }
    let reach = alex(&config);
    let gate = Gate::new(&snapshot, &reach);
    f(&gate)
}

fn query(text: &str, mode: SearchMode) -> NoteQuery {
    NoteQuery {
        pattern: Pattern {
            query: text.to_string(),
            mode,
            case_sensitive: false,
        },
        ..NoteQuery::default()
    }
}

fn words(text: &str) -> NoteQuery {
    query(text, SearchMode::Words)
}

fn literal(text: &str) -> NoteQuery {
    query(text, SearchMode::Literal)
}

fn at(note: &str, line: u32) -> (String, u32) {
    (note.to_string(), line)
}

fn places(hits: &[Hit]) -> Vec<(String, u32)> {
    hits.iter()
        .map(|h| (h.loc.note().to_string(), h.loc.first_line()))
        .collect()
}

fn locs(locs: &[NoteLoc]) -> Vec<(String, u32)> {
    locs.iter()
        .map(|l| (l.note().to_string(), l.first_line()))
        .collect()
}

// `words_are_ranked_and_in_contract_order`
#[test]
fn words_are_ranked_and_in_contract_order() {
    for with_index in [false, true] {
        with_gate("words", with_index, |gate| {
            let hits = search(gate, &words("refund window")).unwrap();
            assert!(
                hits.iter().all(|h| h.text.is_none() && h.line.is_none()),
                "concise"
            );
            assert_eq!(places(&hits)[0], at(WINDOW, 0));
            let notes: std::collections::BTreeSet<String> =
                places(&hits).into_iter().map(|p| p.0).collect();
            assert_eq!(
                notes.into_iter().collect::<Vec<_>>(),
                [WINDOW, MIGRATION, PLAN, REVIEW, HANDBOOK, SYNC, PRICING]
            );
            assert!(places(&hits).contains(&at(WINDOW, 12)));
            assert!(places(&hits).contains(&at(HANDBOOK, 8)), "a source line");
            assert!(!places(&hits).contains(&at(PLATFORM, 24)));
            for pair in hits.windows(2) {
                let (a, b) = (&pair[0], &pair[1]);
                let (pa, pb) = (
                    places(std::slice::from_ref(a)),
                    places(std::slice::from_ref(b)),
                );
                assert!(a.score > b.score || (a.score == b.score && pa < pb));
            }
            assert!(hits.iter().all(|h| h.score > 0.0));
            let mut limited = words("refund window");
            limited.limit = 3;
            let top = search(gate, &limited).unwrap();
            assert_eq!(places(&top), places(&hits)[..3]);
            assert_eq!(
                places(&search(gate, &words("IDEMPOT")).unwrap()),
                [at(SAM, 17), at(SYNC, 12)]
            );
            assert!(
                search(gate, &words("dempotency")).unwrap().is_empty(),
                "not the middle of a word"
            );
            assert!(search(gate, &words("refund zebra")).unwrap().is_empty());
            assert!(!search(gate, &words("- refund")).unwrap().is_empty());
            assert!(search(gate, &words("-> refund")).unwrap().is_empty());
            let mut fenced = words("fenced");
            fenced.path = Some(PLATFORM.to_string());
            assert!(search(gate, &fenced).unwrap().is_empty());
            // Partial matches: at least half the words, most words first.
            let partial = search_partial(gate, &words("refund zebra window")).unwrap();
            assert!(!partial.is_empty());
            assert!(partial.iter().all(|h| h.matched == Some(2)));
            assert_eq!(
                search(gate, &words("")).unwrap_err().code(),
                "invalid_argument"
            );
        });
    }
}

// `a_note_is_read_by_path_or_by_title`
#[test]
fn a_note_is_read_by_path_or_by_title() {
    with_gate("read", false, |gate| {
        let text = fixture_file(WINDOW);
        let whole = read(gate, None, WINDOW, None, 400, false).unwrap();
        assert_eq!(whole.text, text, "verbatim");
        assert!(!whole.truncated && whole.next.is_none());
        assert_eq!(
            (whole.loc.note(), whole.loc.lines()),
            (WINDOW, Some([1, 18]))
        );
        assert_eq!(whole.loc.vault(), VAULT);
        assert_eq!(whole.loc.checksum(), note_checksum(text.as_bytes()));
        assert!(whole.lines.is_none(), "concise");
        let anchors = whole.anchors.as_ref().unwrap();
        assert_eq!(anchors.len(), 1);
        assert_eq!(anchors[0].line, 13);
        assert!(
            anchors[0]
                .anchor
                .ends_with(&format!("#RefundService.check_window@{COMMIT}"))
        );
        for name in [
            "Refund window",
            "decisions/refund-window",
            " decisions/refund-window.md ",
            "refund window",
        ] {
            assert_eq!(
                read(gate, None, name, None, 400, false).unwrap(),
                whole,
                "{name:?}"
            );
            assert_eq!(
                read(gate, Some(VAULT), name, None, 400, false).unwrap(),
                whole,
                "{name:?}"
            );
        }
        for missing in ["No such note", "decisions", "decisions/", "", "sources"] {
            assert_eq!(
                read(gate, None, missing, None, 400, false)
                    .unwrap_err()
                    .code(),
                "not_found",
                "{missing:?}"
            );
        }
        let span = read(gate, None, WINDOW, Some([12, 13]), 400, false).unwrap();
        let expected: String = text
            .lines()
            .skip(11)
            .take(2)
            .map(|l| format!("{l}\n"))
            .collect();
        assert_eq!(span.text, expected);
        assert_eq!(span.loc.lines(), Some([12, 13]));
        let cut = read(gate, None, WINDOW, Some([12, 14]), 2, true).unwrap();
        assert!(cut.truncated);
        assert_eq!(cut.next, Some([14, 14]));
        assert_eq!(cut.lines.as_ref().unwrap().len(), 2);
        let cut = read(gate, None, WINDOW, None, 5, false).unwrap();
        assert_eq!((cut.truncated, cut.next), (true, Some([6, 18])));
        assert!(
            cut.anchors.as_ref().unwrap().is_empty(),
            "the anchor is outside the span"
        );
        assert_eq!(cut.text.lines().count(), 5);
        assert_eq!(
            read(gate, None, WINDOW, Some([17, 400]), 400, false)
                .unwrap()
                .loc
                .lines(),
            Some([17, 18])
        );
        for bad in [[0, 3], [5, 4], [19, 30]] {
            assert_eq!(
                read(gate, None, WINDOW, Some(bad), 400, false)
                    .unwrap_err()
                    .code(),
                "invalid_argument"
            );
        }
        let source = read(gate, None, "Payments sync 2026-09-14", None, 400, true).unwrap();
        assert_eq!(source.text, fixture_file(SYNC));
        assert!(source.anchors.is_none() && source.lines.is_none());
    });
}

// `a_detailed_read_lists_every_observation_line` (the parts without drift)
#[test]
fn a_detailed_read_lists_every_observation_line() {
    with_gate("detailed", false, |gate| {
        let r = read(gate, None, WINDOW, None, 400, true).unwrap();
        let lines = r.lines.as_ref().unwrap();
        assert_eq!(lines.len(), 3);
        let first = &lines[0];
        assert_eq!(
            (first.category.as_str(), first.loc.lines()),
            ("decision", Some([12, 12]))
        );
        assert_eq!(first.author.id, "5d4553b9");
        assert_eq!(first.author.actor, "agent:claude-code");
        assert_eq!(first.author.chain, ["person:alex", "agent:claude-code"]);
        assert_eq!(first.written.as_deref(), Some("2026-09-15"));
        assert_eq!(first.date.as_deref(), Some("2026-09-14"));
        let valid = first.valid.as_ref().unwrap();
        assert_eq!(
            (valid.from.as_str(), valid.to.as_deref()),
            ("2026-09-14", Some("2027-01-01"))
        );
        assert_eq!(first.sources.len(), 1);
        assert_eq!(
            (
                first.sources[0].target.as_str(),
                first.sources[0].at.as_deref(),
                first.sources[0].resolved
            ),
            ("Payments sync 2026-09-14", Some("m1"), true)
        );
        assert_eq!(first.write_id.as_deref(), Some("a1a1a1a1a1a1.1"));
        assert_eq!(lines[1].anchors.len(), 1);
        let third = &lines[2];
        assert_eq!(third.category, "supersedes");
        assert_eq!(third.pointers.len(), 1);
        assert_eq!(third.pointers[0].type_.as_str(), "supersedes");
        assert!(third.pointers[0].resolved);
        assert_eq!(
            Some(third.pointers[0].line_id.as_str()),
            first.loc.line_id()
        );
    });
}

// `a_replaced_line_names_the_lines_that_supersede_it`
#[test]
fn a_replaced_line_names_the_lines_that_supersede_it() {
    with_gate("superseded", false, |gate| {
        let retry = read(gate, None, RETRY, None, 400, false).unwrap();
        let by: Vec<(u32, Vec<(String, u32)>)> = retry
            .superseded
            .iter()
            .map(|s| (s.line, locs(&s.by)))
            .collect();
        assert_eq!(by, [(10, vec![at(RETRY, 11)])]);
        let retry = read(gate, None, RETRY, None, 400, true).unwrap();
        let lines = retry.lines.as_ref().unwrap();
        assert_eq!(locs(&lines[0].superseded_by), [at(RETRY, 11)]);
        assert_eq!(lines[0].superseded_by[0].line_id(), lines[1].loc.line_id());
        assert!(lines[1].superseded_by.is_empty());
        assert_eq!(lines[1].category, "supersedes", "the older name, answered");
        let window = read(gate, None, WINDOW, None, 400, false).unwrap();
        let by: Vec<(u32, Vec<(String, u32)>)> = window
            .superseded
            .iter()
            .map(|s| (s.line, locs(&s.by)))
            .collect();
        assert_eq!(by, [(12, vec![at(WINDOW, 14)])]);
        assert!(
            read(gate, None, WINDOW, Some([13, 14]), 400, false)
                .unwrap()
                .superseded
                .is_empty()
        );
        let hits = search(gate, &literal("retried five times")).unwrap();
        assert_eq!(places(&hits[..1]), [at(RETRY, 10)]);
        assert_eq!(locs(&hits[0].superseded_by), [at(RETRY, 11)]);
        let hits = search(gate, &literal("capped at three")).unwrap();
        assert!(hits[0].superseded_by.is_empty());
        // Either name filters for both.
        for kind in ["supersedes", "superseded"] {
            let filter = LineFilter {
                kinds: vec![kind.to_string()],
                ..LineFilter::default()
            };
            let page = observations(gate, None, None, &filter, 0, 100).unwrap();
            let found: Vec<(String, u32)> = page
                .lines
                .iter()
                .map(|l| (l.loc.note().to_string(), l.loc.first_line()))
                .collect();
            assert_eq!(found, [at(WINDOW, 14), at(RETRY, 11)], "{kind}");
            assert!(!page.more);
        }
        // The chain of the replaced line, and of the line that replaces it.
        let old = lines[0].loc.line_id().unwrap();
        let chain = supersession_chain(gate, None, RETRY, old).unwrap();
        assert_eq!(chain.newer.len(), 1);
        assert_eq!(
            (chain.newer[0].depth, chain.newer[0].line.first_line()),
            (1, 11)
        );
        assert!(chain.older.is_empty() && !chain.cut);
        let new = lines[1].loc.line_id().unwrap();
        let chain = supersession_chain(gate, None, "Retry policy", new).unwrap();
        assert!(chain.newer.is_empty());
        assert_eq!(chain.older.len(), 1);
        assert_eq!(chain.older[0].line.first_line(), 10);
        assert_eq!(
            supersession_chain(gate, None, RETRY, "000000000000")
                .unwrap_err()
                .code(),
            "not_found"
        );
    });
}

// `filters_are_conditions_on_observation_lines` (a part), with the listing by filter.
#[test]
fn filters_are_conditions_on_observation_lines() {
    with_gate("filters", false, |gate| {
        // By author id, by kind of author, by date, and what held on a day.
        let by = |filter: &LineFilter| -> Vec<(String, u32)> {
            observations(gate, None, None, filter, 0, 1000)
                .unwrap()
                .lines
                .iter()
                .map(|l| (l.loc.note().to_string(), l.loc.first_line()))
                .collect()
        };
        let mut f = LineFilter::default();
        f.author = Some(AuthorFilter {
            id: Some("5d4553b9".to_string()),
            ..AuthorFilter::default()
        });
        assert_eq!(by(&f), [at(WINDOW, 12), at(WINDOW, 13)]);
        let mut f = LineFilter::default();
        f.author = Some(AuthorFilter {
            kind: Some(exo_write::AuthorKind::Unknown),
            ..AuthorFilter::default()
        });
        assert_eq!(by(&f), [at(PRIYA, 3), at(PRIYA, 5)]);
        let mut f = LineFilter::default();
        f.provenance = vec![exo_vault::Provenance::Hunch];
        assert!(by(&f).contains(&at(SAM, 16)));
        // The refund window on two days: the old decision, then the one that replaced it.
        let mut f = LineFilter::default();
        f.kinds = vec!["decision".to_string(), "supersedes".to_string()];
        f.as_of = exo_vault::NoteDate::parse("2026-12-01");
        let then = observations(gate, None, Some("decisions/refund-window.md"), &f, 0, 10).unwrap();
        assert_eq!(then.lines.len(), 1);
        assert_eq!(then.lines[0].loc.first_line(), 12);
        f.as_of = exo_vault::NoteDate::parse("2027-01-01");
        let now = observations(gate, None, Some("decisions/refund-window.md"), &f, 0, 10).unwrap();
        assert_eq!(now.lines.len(), 1);
        assert_eq!(now.lines[0].loc.first_line(), 14);
        // Paging: a page, and whether more follow.
        let all = observations(gate, None, None, &LineFilter::default(), 0, 1000).unwrap();
        assert_eq!(all.lines.len(), 28);
        let page = observations(gate, None, None, &LineFilter::default(), 5, 10).unwrap();
        assert!(page.more);
        assert_eq!(page.lines[..], all.lines[5..15]);
        let last = observations(gate, None, None, &LineFilter::default(), 20, 8).unwrap();
        assert!(!last.more);
        assert_eq!(last.lines.len(), 8);
        // The same filters narrow a search to observation lines.
        let mut q = words("refund");
        q.filter.kinds = vec!["decision".to_string()];
        let hits = search(gate, &q).unwrap();
        assert!(!hits.is_empty());
        assert!(hits.iter().all(|h| h.loc.line_id().is_some()));
        let groups = search_groups(gate, &words("refund"), "kind").unwrap();
        assert!(
            groups.iter().any(|g| g.key.is_empty()),
            "hits that are no observation line"
        );
        assert_eq!(
            search_groups(gate, &words("refund"), "nope")
                .unwrap_err()
                .code(),
            "invalid_argument"
        );
    });
}

fn edges(links: &[Link]) -> Vec<String> {
    let end = |end: &LinkEnd| match end {
        LinkEnd::Repo(r) => r.clone(),
        LinkEnd::Commit { repo, .. } => format!("{repo}@"),
        LinkEnd::Code(c) => {
            let part = match (&c.symbol, c.lines) {
                (Some(s), _) => format!("#{s}"),
                (None, Some([a, b])) => format!("#L{a}-L{b}"),
                (None, None) => String::new(),
            };
            format!("{}/{}{part}", c.repo, c.path)
        }
        LinkEnd::Note(n) => match n.lines() {
            Some([line, _]) => format!("{}:{line}", n.note()),
            None => n.note().to_string(),
        },
    };
    links
        .iter()
        .map(|l| {
            let name = match &l.name {
                Some(n) => format!(" {n}"),
                None => String::new(),
            };
            format!(
                "{} {}{name} {}:{} -> {}",
                l.depth,
                l.kind.as_str(),
                l.from.note(),
                l.from.first_line(),
                end(&l.to)
            )
        })
        .collect()
}

fn note(name: &str) -> LinkSubject {
    LinkSubject::Note {
        vault: None,
        note: name.to_string(),
        line_id: None,
    }
}

// `links_of_a_note_in_both_directions`
#[test]
fn links_of_a_note_in_both_directions() {
    with_gate("links", false, |gate| {
        let get = |s: LinkSubject, out: bool, inc: bool| links(gate, &s, out, inc, false).unwrap();
        assert_eq!(
            edges(&get(note(PLAN), true, false)),
            [
                format!("1 evidence {PLAN}:12 -> {MIGRATION}"),
                format!("1 relation mentions {PLAN}:12 -> {MIGRATION}"),
                format!("1 relation src {PLAN}:12 -> {PRICING}"),
                format!("1 relation follows {PLAN}:16 -> {MIGRATION}"),
            ]
        );
        assert_eq!(
            edges(&get(note("Q1 plan"), false, true)),
            [
                format!("1 evidence {REVIEW}:12 -> {PLAN}"),
                format!("1 evidence {REVIEW}:13 -> {PLAN}"),
                format!("1 evidence {REVIEW}:14 -> {PLAN}"),
                format!("1 relation endorses {REVIEW}:14 -> {PLAN}:12"),
            ]
        );
        assert!(get(note(PLAN), false, false).is_empty());
        assert_eq!(get(note(PLAN), true, true).len(), 8);
        let whole = read(gate, None, WINDOW, None, 400, true).unwrap();
        let decision = whole.lines.as_ref().unwrap()[0]
            .loc
            .line_id()
            .unwrap()
            .to_string();
        let line = LinkSubject::Note {
            vault: None,
            note: WINDOW.to_string(),
            line_id: Some(decision),
        };
        assert_eq!(
            edges(&get(line.clone(), true, false)),
            [
                format!("1 evidence {WINDOW}:12 -> {HANDBOOK}"),
                format!("1 evidence {WINDOW}:12 -> {SYNC}"),
                format!("1 relation src {WINDOW}:12 -> {SYNC}"),
            ]
        );
        assert_eq!(
            edges(&get(line, false, true)),
            [format!("1 relation supersedes {WINDOW}:14 -> {WINDOW}:12")]
        );
        let out = get(note(WINDOW), true, false);
        let anchor = out.iter().find(|l| l.kind == LinkKind::Anchor).unwrap();
        assert_eq!(
            edges(std::slice::from_ref(anchor)),
            [format!(
                "1 anchor {WINDOW}:13 -> {PAYMENTS}/src/refund.rs#RefundService.check_window"
            )]
        );
        let written = anchor.anchor.as_ref().unwrap();
        assert_eq!(
            written.anchor,
            format!("code://{PAYMENTS}/src/refund.rs#RefundService.check_window@{COMMIT}")
        );
        assert_eq!(written.line, 13);
        match &anchor.to {
            LinkEnd::Code(code) => assert_eq!(code.commit, COMMIT),
            other => panic!("{other:?}"),
        }
        assert!(anchor.text.is_none(), "concise");
        let detailed = links(gate, &note(PLAN), true, false, true).unwrap();
        assert!(
            detailed
                .iter()
                .all(|l| l.text.as_deref().is_some_and(|t| t.starts_with("- ")))
        );
        assert_eq!(
            detailed[3].text.as_deref(),
            Some("- follows [[Ledger Migration]]")
        );
        assert_eq!(
            edges(&get(note(PRIYA), true, false)),
            [
                format!("1 relation src {PRIYA}:4 -> {SYNC}"),
                format!("1 relation works_on {PRIYA}:7 -> {MIGRATION}")
            ]
        );
        assert_eq!(
            edges(&get(note(THREAD), false, true)),
            [
                format!("1 relation src {MIGRATION}:13 -> {THREAD}"),
                format!("1 relation src {REVIEW}:13 -> {THREAD}")
            ]
        );
        for subject in [
            note("No such note"),
            LinkSubject::Note {
                vault: None,
                note: WINDOW.to_string(),
                line_id: Some("000000000000".to_string()),
            },
        ] {
            assert_eq!(
                links(gate, &subject, true, true, false).unwrap_err().code(),
                "not_found"
            );
        }
        // Into code, a walk, and groups.
        let code = LinkSubject::Code {
            repo: PAYMENTS.to_string(),
            path: Some("src/refund.rs".to_string()),
            symbol: None,
        };
        let into = links(gate, &code, true, true, false).unwrap();
        assert!(
            into.iter().any(|l| l.kind == LinkKind::Anchor)
                && into.iter().any(|l| l.kind == LinkKind::Evidence)
        );
        assert!(links(gate, &code, true, false, false).unwrap().is_empty());
        let walk = links_walk(gate, &note(PLAN), true, true, &[], 3, false).unwrap();
        assert!(walk.len() > 8);
        assert_eq!(walk[..8], get(note(PLAN), true, true)[..]);
        assert!(walk.iter().any(|l| l.depth == 3));
        let by_kind = link_groups(gate, &walk, "kind").unwrap();
        let total: u64 = by_kind.iter().map(|g| g.count).sum();
        assert_eq!(total, walk.len() as u64);
        assert_eq!(
            link_groups(gate, &walk, "drift").unwrap_err().code(),
            "not_indexed"
        );
    });
}

// `a_title_that_names_several_notes_is_ambiguous`, in one vault and across two.
#[test]
fn a_title_that_names_several_notes_is_ambiguous() {
    let config = fixture_config();
    let mut world = fixture_world(&config, "ambiguous");
    world
        .set_note(VAULT, "a/one.md", b"---\ntitle: Twin\n---\n".to_vec())
        .unwrap();
    world
        .set_note(VAULT, "b/two.md", b"# Twin\n".to_vec())
        .unwrap();
    world
        .set_note(
            "org",
            "decisions/refund-window.md",
            b"# Refund window\n".to_vec(),
        )
        .unwrap();
    let index = world.index().unwrap();
    let docs = world.documents();
    let snapshot = Snapshot::bind(index, &docs, &config.repo_id_refs());
    let reach = alex(&config);
    let gate = Gate::new(&snapshot, &reach);
    match read(&gate, None, "Twin", None, 10, false).unwrap_err() {
        Error::Ambiguous {
            message,
            candidates,
        } => {
            assert_eq!(message, "2 notes have the title \"Twin\"");
            let notes: Vec<&str> = candidates.iter().map(|c| c.note()).collect();
            assert_eq!(notes, ["a/one.md", "b/two.md"]);
        }
        other => panic!("{other:?}"),
    }
    assert_eq!(
        read(&gate, None, "a/one.md", None, 10, false)
            .unwrap()
            .loc
            .note(),
        "a/one.md"
    );
    match read(&gate, None, WINDOW, None, 10, false).unwrap_err() {
        Error::Ambiguous {
            message,
            candidates,
        } => {
            assert_eq!(
                message,
                format!("2 vaults hold a note named {WINDOW:?}: give vault to choose one")
            );
            let vaults: Vec<&str> = candidates.iter().map(|c| c.vault()).collect();
            assert_eq!(vaults, ["org", VAULT]);
        }
        other => panic!("{other:?}"),
    }
    assert_eq!(
        read(&gate, Some("org"), WINDOW, None, 10, false)
            .unwrap()
            .text,
        "# Refund window\n"
    );
    let missing = read(&gate, Some("team/ghost"), WINDOW, None, 10, false).unwrap_err();
    assert_eq!(
        missing.message(),
        format!(
            "no note in vault team/ghost has the path or the title {WINDOW:?} (a title is matched whole, with case ignored only when no title matches exactly; frontmatter aliases are not looked at)"
        )
    );
}
