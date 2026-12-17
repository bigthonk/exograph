---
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
