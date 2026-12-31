//! The reference's fixture vault (`fixtures/vault/`), file for file: generated from the
//! committed directory, since the dialect has no `include_bytes!`. It is the private
//! vault of `alex` (`person/alex`).

/// `(path relative to the vault, content)`, in path order.
pub const FILES: &[(&str, &str)] = &[
    (
        ".exograph/authors/21087dc5.md",
        r###"---
type: author
id: 21087dc5
kind: human
actor: person:alex
chain: person:alex
identity_trust: local
created: 2026-12-02
---
"###,
    ),
    (
        ".exograph/authors/565b99a4.md",
        r###"---
type: author
id: 565b99a4
kind: ai
actor: agent:research-bot
chain: person:alex > agent:research-bot
owners: agent:research-bot=person:alex
identity_trust: local
model: example/research-1
model_trust: configured
harness: research-harness
harness_trust: configured
created: 2026-10-03
---
"###,
    ),
    (
        ".exograph/authors/5d4553b9.md",
        r###"---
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
"###,
    ),
    (
        ".exograph/authors/d27ebabf.md",
        r###"---
type: author
id: d27ebabf
kind: ai
actor: agent:claude-code
chain: person:alex > agent:claude-code
owners: agent:claude-code=person:alex
identity_trust: local
model: anthropic/claude-fable-5-2
model_trust: client-reported
harness: claude-code 2.2.0
harness_trust: client-reported
created: 2026-11-29
---
"###,
    ),
    (
        ".exograph/authors/deadbeef.md",
        r###"---
type: author
id: deadbeef
kind: human
principal: alex
agent: claude-code
created: 2026-10-10
---
"###,
    ),
    (
        ".exograph/writes/2026-09/a1a1a1a1a1a1.jsonl",
        r###"{"v":1,"id":"a1a1a1a1a1a1.1","order":1,"time":"2026-09-15T09:30:00Z","session":"a1a1a1a1a1a1","author":"5d4553b9","vault":"person/alex","note":"decisions/refund-window.md","before":null,"after":"sha256:80a0d30168661095fabc3d4925bc3062baaa7d101d82705391125af54fc3496a","lines":["- [decision] @effective:2026-09-14 The refund window is 30 days #stated (by:claude-code@5d4553b9 2026-09-15) src:[[Payments sync 2026-09-14]] @m1 (2026-09-14)","- [rule] A refund request older than the window is declined automatically, in code://example.test/acme/payments/src/refund.rs#RefundService.check_window@3c9d0e1f2a3b4c5d6e7f8a9b0c1d2e3f4a5b6c7d #inferred (by:claude-code@5d4553b9 2026-09-15) src:[[Refund policy handbook]] p.7 (2026-09-15)","- applies_to [[Payments Platform]]"],"served":{"code":[],"commits":[],"notes":[{"path":"sources/meetings/payments-sync-2026-09-14.md","checksum":"sha256:a7eaa93f1ddca5b6e8aa598ea9d59d94dbcf3e18526199ee0990f587e21939b1"},{"path":"sources/docs/refund-policy.md","checksum":"sha256:982cff79a63c9d0f0543f9b3e3cc3cf5a4f455700523a27eeb0d425e2b9ebe60"}],"tools":{"read":2,"search":2}}}
"###,
    ),
    (
        ".exograph/writes/2026-10/b2b2b2b2b2b2.jsonl",
        r###"{"v":1,"id":"b2b2b2b2b2b2.1","order":2,"time":"2026-10-03T14:20:00Z","session":"b2b2b2b2b2b2","author":"565b99a4","vault":"person/alex","note":"projects/ledger-migration.md","before":null,"after":"sha256:dde3680f1639bec1578b39b835c225239e1eb818ba8db03b4d11e0ebc77808a0","lines":["- [fact] Refunds will be computed from ledger entries after the migration #inferred (by:research-bot@565b99a4 2026-10-03) src:[[Payments sync 2026-09-14]] @m4 (2026-09-14)","- [status] Card payments are dual-written to the new ledger #stated (by:research-bot@565b99a4 2026-10-03) src:[[Ledger thread 2026-10-02]] @m1 (2026-10-02)","- [risk] The 30 day window in [[Refund window]] is checked against order data that the migration removes #hunch (by:research-bot@565b99a4 2026-10-03) src:[[sources/meetings/payments-sync-2026-09-14.md]] @m4 (2026-10-03)","- depends_on [[Refund window]]","- part_of [[Payments Platform]]"],"served":{"code":["code://example.test/acme/payments/src/refund.rs#RefundService.issue@3c9d0e1f2a3b4c5d6e7f8a9b0c1d2e3f4a5b6c7d"],"commits":["code://example.test/acme/payments@3c9d0e1f2a3b4c5d6e7f8a9b0c1d2e3f4a5b6c7d"],"notes":[{"path":"decisions/refund-window.md","checksum":"sha256:80a0d30168661095fabc3d4925bc3062baaa7d101d82705391125af54fc3496a"}],"tools":{"links":1,"read":3}}}
"###,
    ),
    (
        ".exograph/writes/2026-11/c3c3c3c3c3c3.jsonl",
        r###"{"v":1,"id":"c3c3c3c3c3c3.1","order":3,"time":"2026-11-29T08:10:00Z","session":"c3c3c3c3c3c3","author":"d27ebabf","vault":"person/alex","note":"projects/q1-plan.md","before":null,"after":"sha256:acac75c32d47fa06875dc170f13e2b830c0f28e39cb12602f02f0089f0ec16b3","lines":["- [plan] Finish the migration in [[Ledger Migration]] before the refund window changes #inferred (by:claude-code@d27ebabf 2026-11-29) src:[[Pricing review 2026-11-28]] @m4 (2026-11-28)","- follows [[Ledger Migration]]"],"served":{"code":[],"commits":[],"notes":[{"path":"projects/ledger-migration.md","checksum":"sha256:dde3680f1639bec1578b39b835c225239e1eb818ba8db03b4d11e0ebc77808a0"}],"tools":{"read":1,"search":4}}}
{"v":1,"id":"c3c3c3c3c3c3.2","order":4,"time":"2026-11-29T08:15:00Z","session":"c3c3c3c3c3c3","author":"d27ebabf","vault":"person/alex","note":"decisions/refund-window.md","before":"sha256:80a0d30168661095fabc3d4925bc3062baaa7d101d82705391125af54fc3496a","after":"sha256:ef8f64e09791c065c529857eccb59e6f8acd139eac6312d03ddd3a45c400ace8","lines":["- [supersedes] @effective:2027-01-01 The window becomes 45 days, replacing [[Refund window#^d7e2abc9b87a]] #stated (by:claude-code@d27ebabf 2026-11-29) src:[[Pricing review 2026-11-28]] @m4 (2026-11-28)"],"served":{"code":[],"commits":[],"notes":[{"path":"projects/ledger-migration.md","checksum":"sha256:dde3680f1639bec1578b39b835c225239e1eb818ba8db03b4d11e0ebc77808a0"},{"path":"decisions/refund-window.md","checksum":"sha256:80a0d30168661095fabc3d4925bc3062baaa7d101d82705391125af54fc3496a"}],"tools":{"read":2,"search":4}}}
"###,
    ),
    (
        ".exograph/writes/2026-12/d4d4d4d4d4d4.jsonl",
        r###"{"v":1,"id":"d4d4d4d4d4d4.1","order":5,"time":"2026-12-02T17:05:00Z","session":"d4d4d4d4d4d4","author":"21087dc5","vault":"person/alex","note":"reviews/2026-12-review.md","before":null,"after":"sha256:1afa74ba7941247e2d029ebaf616cf248e8089f10c659c708ca0893f0a25f24a","lines":["- [endorsed] Checked against the refund handler [[Refund window#^3db758c219f4]] #stated (by:alex@21087dc5 2026-12-02) (unsourced - owner fiat, review 2026-12-02) (2026-12-02)","- [contradiction] Bank transfers are not dual-written, so [[Ledger Migration#^caad44fd638d]] holds for cards only #stated (by:alex@21087dc5 2026-12-02) src:[[Ledger thread 2026-10-02]] @m2 (2026-12-02)","- [endorsed] The order of work in [[projects/q1-plan.md#^26d1f3b6c03b]] is right #stated (by:alex@21087dc5 2026-12-02) (unsourced - owner fiat, review 2026-12-02) (2026-12-02)"],"served":{"code":[],"commits":[],"notes":[{"path":"decisions/refund-window.md","checksum":"sha256:ef8f64e09791c065c529857eccb59e6f8acd139eac6312d03ddd3a45c400ace8"},{"path":"projects/ledger-migration.md","checksum":"sha256:dde3680f1639bec1578b39b835c225239e1eb818ba8db03b4d11e0ebc77808a0"},{"path":"projects/q1-plan.md","checksum":"sha256:acac75c32d47fa06875dc170f13e2b830c0f28e39cb12602f02f0089f0ec16b3"}],"tools":{"read":3}}}
"###,
    ),
    (
        ".exograph/writes/2026-12/e5e5e5e5e5e5.jsonl",
        r###"{"after":"sha256:0000000000000000000000000000000000000000000000000000000000000000","author":"d27ebabf","before":"sha256:acac75c32d47fa06875dc170f13e2b830c0f28e39cb12602f02f0089f0ec16b3","id":"e5e5e5e5e5e5.1","lines":["- [plan] A line that never reached the note #hunch (by:claude-code@00000000 2026-12-03) (unsourced - owner fiat, nowhere) (2026-12-03)"],"note":"projects/q1-plan.md","served":{"code":[],"commits":[],"notes":[],"tools":{}},"session":"e5e5e5e5e5e5","time":"2026-12-03T10:00:00Z","v":1}
"###,
    ),
    (
        "decisions/refund-window.md",
        r###"---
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
"###,
    ),
    (
        "decisions/retry-policy.md",
        r###"---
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
"###,
    ),
    (
        "people/priya-nair.md",
        r###"# Priya Nair

- [role] Runs the ledger migration
- [fact] Asked not to ship in the last week of a quarter #stated (by:alex 2026-09-14) src:[[Payments sync 2026-09-14]] @m6 (2026-09-14)
- [contact] Usually reachable in the payments channel (unsourced - owner fiat, hallway 2026-09)

- works_on [[Ledger Migration]]
- reports_to [[Alex Moreau]]
"###,
    ),
    (
        "people/sam-field.md",
        r###"---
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
"###,
    ),
    (
        "projects/ledger-migration.md",
        r###"---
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
"###,
    ),
    (
        "projects/payments-platform.md",
        r###"---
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
"###,
    ),
    (
        "projects/q1-plan.md",
        r###"---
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
"###,
    ),
    (
        "reviews/2026-12-review.md",
        r###"---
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
"###,
    ),
    (
        "sources/chats/ledger-thread-2026-10-02.md",
        r###"# Ledger thread 2026-10-02

m1 Priya: the dual-write to the new ledger is on for card payments.
m2 Sam: bank transfers are not dual-written yet.
m3 Priya: the backfill covers entries since 2025-01-01.

- [note] a line in a source is text, not an observation #stated
- depends_on [[Payments Platform]]
"###,
    ),
    (
        "sources/docs/refund-policy.md",
        r###"---
title: Refund policy handbook
type: document
---
# Refund policy handbook

p.3 Refunds are issued to the original payment method.
p.7 A refund request older than the refund window is declined automatically.
p.12 Partial refunds are allowed once per order.
"###,
    ),
    (
        "sources/meetings/payments-sync-2026-09-14.md",
        r###"---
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
"###,
    ),
    (
        "sources/meetings/pricing-review-2026-11-28.md",
        r###"---
title: "Pricing review 2026-11-28"
type: meeting
---
# Pricing review 2026-11-28

m1 Alex: every price lookup goes through the pricing client.
m2 Priya: quotes were served from the legacy cache from June 10 until July 27.
m3 Sam: the cache was switched off on July 27.
m4 Alex: the refund window becomes 45 days on January 1.
"###,
    ),
];
