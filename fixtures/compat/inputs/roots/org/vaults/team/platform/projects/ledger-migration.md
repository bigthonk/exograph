---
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
