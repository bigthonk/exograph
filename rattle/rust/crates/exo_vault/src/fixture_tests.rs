//! The reference's fixture vault (`fixtures/vault/`, written by `tests/vault_fixture`),
//! read as text. The reference's `tests/vault.rs` indexes it into SQLite and checks the
//! rows; these tests check what of those rows the parser alone decides: lines,
//! categories, tags, stamps, dates, pointers and anchors. What the indexer adds
//! (resolved authors and targets, validity closed by supersession, drift) is not here.
//!
//! The notes are copied byte for byte from the committed fixture.

use exo_hash::line_id;

use crate::model::{Layer, ParsedNote};
use crate::parse_note;

const PAYMENTS: &str = "example.test/acme/payments";
const COMMIT: &str = "3c9d0e1f2a3b4c5d6e7f8a9b0c1d2e3f4a5b6c7d";

const WINDOW: &str = "decisions/refund-window.md";
const RETRY: &str = "decisions/retry-policy.md";
const PRIYA: &str = "people/priya-nair.md";
const SAM: &str = "people/sam-field.md";
const MIGRATION: &str = "projects/ledger-migration.md";
const PLATFORM: &str = "projects/payments-platform.md";
const PLAN: &str = "projects/q1-plan.md";
const REVIEW: &str = "reviews/2026-12-review.md";
const SYNC: &str = "sources/meetings/payments-sync-2026-09-14.md";

const RETRY_OLD: &str = "- [decision] Card declines are retried five times #stated (by:alex 2026-03-02) (unsourced - owner fiat, planning 2026-03-02) (2026-03-02)";

/// Every note of the fixture: its path in the vault and its text.
const NOTES: [(&str, &str); 12] = [
    (
        "decisions/refund-window.md",
        r#"---
title: Refund window
type: decision
derived: true
author: claude-code
created: 2026-09-15
---
# Refund window

## Observations

- [decision] @effective:2026-09-14 The refund window is 30 days #stated (by:claude-code@5d4553b9 2026-09-15) src:[[Payments sync 2026-09-14]] @m1 (2026-09-14)
- [rule] A refund request older than the window is declined automatically, in code://example.test/acme/payments/src/refund.rs#RefundService.check_window@3c9d0e1f2a3b4c5d6e7f8a9b0c1d2e3f4a5b6c7d #inferred (by:claude-code@5d4553b9 2026-09-15) src:[[Refund policy handbook]] p.7 (2026-09-15)
- [supersedes] @effective:2027-01-01 The window becomes 45 days, replacing [[Refund window#^d7e2abc9b87a]] #stated (by:claude-code@d27ebabf 2026-11-29) src:[[Pricing review 2026-11-28]] @m4 (2026-11-28)

## Relations

- applies_to [[Payments Platform]]
"#,
    ),
    (
        "decisions/retry-policy.md",
        r#"---
title: Retry policy
type: decision
author: alex
---
# Retry policy

## Observations

- [decision] Card declines are retried five times #stated (by:alex 2026-03-02) (unsourced - owner fiat, planning 2026-03-02) (2026-03-02)
- [superseded] Retries are capped at three, replacing [[Retry policy#^55963dbb9766]] #stated (by:alex 2026-09-14) src:[[Payments sync 2026-09-14]] @m2 (2026-09-14)

## Relations

- applies_to [[Payments Platform]]
"#,
    ),
    (
        "people/priya-nair.md",
        r#"# Priya Nair

- [role] Runs the ledger migration
- [fact] Asked not to ship in the last week of a quarter #stated (by:alex 2026-09-14) src:[[Payments sync 2026-09-14]] @m6 (2026-09-14)
- [contact] Usually reachable in the payments channel (unsourced - owner fiat, hallway 2026-09)

- works_on [[Ledger Migration]]
- reports_to [[Alex Moreau]]
"#,
    ),
    (
        "people/sam-field.md",
        r#"---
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
"#,
    ),
    (
        "projects/ledger-migration.md",
        r#"---
title: Ledger Migration
type: project
derived: true
author: research-bot
created: 2026-10-03
---
# Ledger Migration

## Observations

- [fact] Refunds will be computed from ledger entries after the migration #inferred (by:research-bot@565b99a4 2026-10-03) src:[[Payments sync 2026-09-14]] @m4 (2026-09-14)
- [status] Card payments are dual-written to the new ledger #stated (by:research-bot@565b99a4 2026-10-03) src:[[Ledger thread 2026-10-02]] @m1 (2026-10-02)
- [risk] The 30 day window in [[Refund window]] is checked against order data that the migration removes #hunch (by:research-bot@565b99a4 2026-10-03) src:[[sources/meetings/payments-sync-2026-09-14.md]] @m4 (2026-10-03)

## Relations

- depends_on [[Refund window]]
- part_of [[Payments Platform]]
"#,
    ),
    (
        "projects/payments-platform.md",
        r#"---
title: "Payments
  Platform"
type: 'project'
author: claude
tags: [payments, "core systems"]
aliases:
  - Payments
status: active
---
# Payments Platform

The service that charges, refunds and settles. See [[Ledger Migration]] and the
[[Refund policy handbook|handbook]].

## Observations

- [fact] Refunds go through code://example.test/acme/payments/src/refund.rs#RefundService.issue@3c9d0e1f2a3b4c5d6e7f8a9b0c1d2e3f4a5b6c7d #inferred (by:claude 2026-09-15) src:[[Payments sync 2026-09-14]] @m4 (2026-09-14)
- [fact] Retries are capped in code://example.test/acme/payments/src/retry.rs#L12-L40@3c9d0e1f2a3b4c5d6e7f8a9b0c1d2e3f4a5b6c7d #stated (by:claude 2026-09-15) src:[[Payments sync 2026-09-14]] @m2 (2026-09-14)
- [fact] The settlement job is configured in code://example.test/acme/payments/config/settlement%20jobs.toml@3c9d0e1f2a3b4c5d6e7f8a9b0c1d2e3f4a5b6c7d #stated (by:claude 2026-09-15) (unsourced - owner fiat, walkthrough 2026-09-15) (2026-09-15)
- [note] The whole service was read at code://example.test/acme/payments@3c9d0e1f2a3b4c5d6e7f8a9b0c1d2e3f4a5b6c7d (by:claude 2026-09-15)
- [status] @effective[2026-06-10,2026-07-27) Quotes were served from the legacy cache #stated (by:claude 2026-11-29) src:[[Pricing review 2026-11-28]] @m2 (2026-07-27)
- [status] @effective:2026-07-27 The legacy cache is off #stated (by:claude 2026-11-29) src:[[Pricing review 2026-11-28]] @2026-11-28 (2026-11-28)
- [rule] Refunds return to the original payment method #stated (by:alex 2026-10-01) src:[[Refund policy handbook]] p.3 (2026-10-01)
- [rule] No deploys in the last week of a quarter #stated (by:alex 2026-09-14) (unsourced - owner fiat, payments sync 2026-09-14) (2026-09-14)
- [idea] The fraud service may share the retry code code://example.test/acme/fraud/src/retry.rs@0123456789abcdef0123456789abcdef01234567 #hunch (by:claude 2026-10-02) (2026-10-02)
- [fact] An older reading pinned a short commit code://example.test/acme/payments/README.md@3c9d0e1 #inferred (by:claude 2026-09-15) (2026-09-15)

```rust
// - [fact] A line inside a fenced block is not an observation #stated
fn issue() {}
- [fact] Nor is this one #stated (2026-01-01)
```

## Relations

- depends_on [[Ledger Migration]]
- documented_in [[Refund policy handbook]]
- owned_by [[Sam Field]]
"#,
    ),
    (
        "projects/q1-plan.md",
        r#"---
title: Q1 plan
type: note
derived: true
author: claude-code
created: 2026-11-29
---
# Q1 plan

## Observations

- [plan] Finish the migration in [[Ledger Migration]] before the refund window changes #inferred (by:claude-code@d27ebabf 2026-11-29) src:[[Pricing review 2026-11-28]] @m4 (2026-11-28)

## Relations

- follows [[Ledger Migration]]
"#,
    ),
    (
        "reviews/2026-12-review.md",
        r#"---
title: Review 2026-12
type: review
derived: true
author: alex
created: 2026-12-02
---
# Review 2026-12

## Observations

- [endorsed] Checked against the refund handler [[Refund window#^3db758c219f4]] #stated (by:alex@21087dc5 2026-12-02) (unsourced - owner fiat, review 2026-12-02) (2026-12-02)
- [contradiction] Bank transfers are not dual-written, so [[Ledger Migration#^caad44fd638d]] holds for cards only #stated (by:alex@21087dc5 2026-12-02) src:[[Ledger thread 2026-10-02]] @m2 (2026-12-02)
- [endorsed] The order of work in [[projects/q1-plan.md#^26d1f3b6c03b]] is right #stated (by:alex@21087dc5 2026-12-02) (unsourced - owner fiat, review 2026-12-02) (2026-12-02)
"#,
    ),
    (
        "sources/chats/ledger-thread-2026-10-02.md",
        r#"# Ledger thread 2026-10-02

m1 Priya: the dual-write to the new ledger is on for card payments.
m2 Sam: bank transfers are not dual-written yet.
m3 Priya: the backfill covers entries since 2025-01-01.

- [note] a line in a source is text, not an observation #stated
- depends_on [[Payments Platform]]
"#,
    ),
    (
        "sources/docs/refund-policy.md",
        r#"---
title: Refund policy handbook
type: document
---
# Refund policy handbook

p.3 Refunds are issued to the original payment method.
p.7 A refund request older than the refund window is declined automatically.
p.12 Partial refunds are allowed once per order.
"#,
    ),
    (
        "sources/meetings/payments-sync-2026-09-14.md",
        r#"---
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
"#,
    ),
    (
        "sources/meetings/pricing-review-2026-11-28.md",
        r#"---
title: "Pricing review 2026-11-28"
type: meeting
---
# Pricing review 2026-11-28

m1 Alex: every price lookup goes through the pricing client.
m2 Priya: quotes were served from the legacy cache from June 10 until July 27.
m3 Sam: the cache was switched off on July 27.
m4 Alex: the refund window becomes 45 days on January 1.
"#,
    ),
];

fn note(path: &str) -> ParsedNote {
    for (name, text) in NOTES {
        if name == path {
            return parse_note(path, text.as_bytes(), &[PAYMENTS]);
        }
    }
    panic!("no fixture note {path}");
}

fn or_dash(text: Option<String>) -> String {
    text.unwrap_or_else(|| "-".to_string())
}

/// `line|category|provenance|stamp name|stamp id|stamp date|observation date|effective|evidence`.
fn obs(path: &str) -> Vec<String> {
    note(path)
        .observations
        .iter()
        .map(|o| {
            let effective = o.effective.map(|(from, to)| match to {
                Some(to) => format!("{from}..{to}"),
                None => format!("{from}.."),
            });
            format!(
                "{}|{}|{}|{}|{}|{}|{}|{}|{}",
                o.line,
                o.category,
                or_dash(o.provenance.map(|p| p.to_string())),
                or_dash(o.stamp.as_ref().map(|s| s.name.clone())),
                or_dash(o.stamp.as_ref().and_then(|s| s.author_id.clone())),
                or_dash(o.stamp.as_ref().map(|s| s.date.to_string())),
                or_dash(o.obs_date.map(|d| d.to_string())),
                or_dash(effective),
                o.has_evidence
            )
        })
        .collect()
}

/// `line|ord|type|target|line id|at`.
fn rel(path: &str) -> Vec<String> {
    note(path)
        .pointers
        .iter()
        .map(|p| {
            format!(
                "{}|{}|{}|{}|{}|{}",
                p.line,
                p.ord,
                p.type_,
                p.target,
                or_dash(p.to_line_id.clone()),
                or_dash(p.at.clone())
            )
        })
        .collect()
}

#[test]
fn the_fixture_parses_to_the_expected_counts() {
    let mut notes = 0;
    let mut sources = 0;
    let mut observations = 0;
    let mut defects = 0;
    let mut pointers = 0;
    let mut anchors = 0;
    for (path, text) in NOTES {
        let parsed = note(path);
        assert_eq!(parsed.checksum, exo_hash::sha256(text.as_bytes()), "{path}");
        assert_eq!(parsed.lines as usize, text.lines().count(), "{path}");
        notes += 1;
        if parsed.layer == Layer::Source {
            sources += 1;
        }
        observations += parsed.observations.len();
        defects += parsed
            .observations
            .iter()
            .filter(|o| o.provenance.is_none() || !o.has_evidence)
            .count();
        pointers += parsed.pointers.len();
        anchors += parsed.anchors.len();
    }
    // The reference's `the_fixture_indexes_to_the_expected_counts`: 4 sources and 8
    // derived notes, 28 observation lines, 4 of them defects (two lines of Priya's
    // note and one of the platform note carry no tag; one of Sam's has no evidence).
    assert_eq!((notes, sources), (12, 4));
    assert_eq!((observations, defects), (28, 4));
    assert_eq!(anchors, 7);
    assert!(pointers > 30, "{pointers}");
}

#[test]
fn titles_types_and_authors() {
    let platform = note(PLATFORM);
    // A double-quoted title wrapped onto a second line, and a single-quoted type.
    assert_eq!(platform.title, "Payments Platform");
    assert_eq!(platform.type_.as_deref(), Some("project"));
    assert_eq!(platform.author.as_deref(), Some("claude"));
    let priya = note(PRIYA);
    assert_eq!(priya.title, "Priya Nair", "from the heading");
    assert_eq!((priya.type_, priya.author), (None, None));
    assert_eq!(note(SYNC).title, "Payments sync 2026-09-14");
    assert_eq!(note(SYNC).layer, Layer::Source);
    assert_eq!(note(REVIEW).author.as_deref(), Some("alex"));
}

#[test]
fn observation_rows() {
    assert_eq!(
        obs(WINDOW),
        [
            "12|decision|stated|claude-code|5d4553b9|2026-09-15|2026-09-14|2026-09-14..|true",
            "13|rule|inferred|claude-code|5d4553b9|2026-09-15|2026-09-15|-|true",
            "14|supersedes|stated|claude-code|d27ebabf|2026-11-29|2026-11-28|2027-01-01..|true",
        ]
    );
    assert_eq!(
        obs(RETRY),
        [
            // A legacy stamp, and a hand-written supersession under its older name.
            "10|decision|stated|alex|-|2026-03-02|2026-03-02|-|true",
            "11|superseded|stated|alex|-|2026-09-14|2026-09-14|-|true",
        ]
    );
    assert_eq!(
        obs(PRIYA),
        [
            // No tag, no stamp, no evidence.
            "3|role|-|-|-|-|-|-|false",
            "4|fact|stated|alex|-|2026-09-14|2026-09-14|-|true",
            // No tag, but the unsourced marker is evidence.
            "5|contact|-|-|-|-|-|-|true",
        ]
    );
    assert_eq!(
        obs(SAM),
        [
            "15|role|stated|claude|-|2026-09-15|2026-09-14|-|true",
            // No stamp. The observation date is a month.
            "16|preference|hunch|-|-|-|2026-09|-|false",
            "17|fact|inferred|-|-|-|-|-|true",
        ]
    );
    let platform = obs(PLATFORM);
    assert_eq!(platform.len(), 10, "nothing from the fenced block");
    assert_eq!(platform[3], "21|note|-|claude|-|2026-09-15|-|-|true");
    // @effective in both forms.
    assert_eq!(
        platform[4],
        "22|status|stated|claude|-|2026-11-29|2026-07-27|2026-06-10..2026-07-27|true"
    );
    assert_eq!(
        platform[5],
        "23|status|stated|claude|-|2026-11-29|2026-11-28|2026-07-27..|true"
    );
    assert_eq!(
        platform[6],
        "24|rule|stated|alex|-|2026-10-01|2026-10-01|-|true"
    );
    assert_eq!(
        obs(REVIEW),
        [
            "12|endorsed|stated|alex|21087dc5|2026-12-02|2026-12-02|-|true",
            "13|contradiction|stated|alex|21087dc5|2026-12-02|2026-12-02|-|true",
            "14|endorsed|stated|alex|21087dc5|2026-12-02|2026-12-02|-|true",
        ]
    );
    // Line ids are the contract's hash of the line, whoever wrote it.
    assert_eq!(note(RETRY).observations[0].line_id, line_id(RETRY_OLD));
    // Nothing in a source is an observation, a pointer or an anchor.
    for (path, _) in NOTES {
        let parsed = note(path);
        if parsed.layer == Layer::Source {
            assert!(parsed.observations.is_empty(), "{path}");
            assert!(parsed.pointers.is_empty(), "{path}");
            assert!(parsed.anchors.is_empty(), "{path}");
        }
    }
}

#[test]
fn pointer_rows() {
    let window_decision = note(WINDOW).observations[0].line_id.clone();
    assert_eq!(
        rel(WINDOW),
        [
            "12|0|src|Payments sync 2026-09-14|-|m1".to_string(),
            "13|0|src|Refund policy handbook|-|p.7".to_string(),
            // A line that replaces another points at it by its line id.
            format!("14|0|supersedes|Refund window|{window_decision}|-"),
            "14|1|src|Pricing review 2026-11-28|-|m4".to_string(),
            "18|0|applies_to|Payments Platform|-|-".to_string(),
        ]
    );
    assert_eq!(
        rel(PRIYA),
        [
            "4|0|src|Payments sync 2026-09-14|-|m6",
            "7|0|works_on|Ledger Migration|-|-",
            "8|0|reports_to|Alex Moreau|-|-",
        ]
    );
    let platform = rel(PLATFORM);
    // Links in prose are mentions; `[[target|shown]]` points at the target.
    assert_eq!(platform[0], "13|0|mentions|Ledger Migration|-|-");
    assert_eq!(platform[1], "14|0|mentions|Refund policy handbook|-|-");
    // The three positions a citation can carry.
    assert!(platform.contains(&"19|0|src|Payments sync 2026-09-14|-|m2".to_string()));
    assert!(platform.contains(&"23|0|src|Pricing review 2026-11-28|-|2026-11-28".to_string()));
    assert!(platform.contains(&"24|0|src|Refund policy handbook|-|p.3".to_string()));
    assert_eq!(
        platform.len(),
        10,
        "nothing from the fenced block: {platform:#?}"
    );
    // A target may be a path.
    assert!(rel(MIGRATION).contains(&format!("14|1|src|{SYNC}|-|m4")));
    let review = rel(REVIEW);
    assert_eq!(review.len(), 4);
    assert!(review[0].starts_with("12|0|endorses|Refund window|"));
    assert!(review[1].starts_with("13|0|contradicts|Ledger Migration|"));
    assert_eq!(review[2], "13|1|src|Ledger thread 2026-10-02|-|m2");
    assert!(review[3].starts_with(&format!("14|0|endorses|{PLAN}|")));
    // The lines the review points at exist, with those ids.
    let target = review[0].split('|').nth(4).unwrap().to_string();
    assert!(
        note(WINDOW)
            .observations
            .iter()
            .any(|o| o.line_id == target)
    );
}

#[test]
fn anchor_rows() {
    let mut rows = Vec::new();
    for (path, _) in NOTES {
        for (line, ord, anchor) in note(path).anchors {
            rows.push(format!(
                "{path}|{line}|{ord}|{}|{}|{}|{}|{}",
                anchor.repo,
                anchor.path,
                or_dash(anchor.fragment.as_ref().map(|f| f.as_text())),
                anchor.commit,
                anchor.repo_known
            ));
        }
    }
    assert_eq!(
        rows,
        [
            format!(
                "{WINDOW}|13|0|{PAYMENTS}|src/refund.rs|RefundService.check_window|{COMMIT}|true"
            ),
            format!("{PLATFORM}|18|0|{PAYMENTS}|src/refund.rs|RefundService.issue|{COMMIT}|true"),
            format!("{PLATFORM}|19|0|{PAYMENTS}|src/retry.rs|L12-L40|{COMMIT}|true"),
            // The path is decoded.
            format!("{PLATFORM}|20|0|{PAYMENTS}|config/settlement jobs.toml|-|{COMMIT}|true"),
            // A whole commit has an empty path.
            format!("{PLATFORM}|21|0|{PAYMENTS}||-|{COMMIT}|true"),
            // Not a configured repository: its id is the first three segments.
            format!(
                "{PLATFORM}|26|0|example.test/acme/fraud|src/retry.rs|-|0123456789abcdef0123456789abcdef01234567|false"
            ),
            // A short commit is kept as the digits written.
            format!("{PLATFORM}|27|0|{PAYMENTS}|README.md|-|3c9d0e1|true"),
        ]
    );
}
