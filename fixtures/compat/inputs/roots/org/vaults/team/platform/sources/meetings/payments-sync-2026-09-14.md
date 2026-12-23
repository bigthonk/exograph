---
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
