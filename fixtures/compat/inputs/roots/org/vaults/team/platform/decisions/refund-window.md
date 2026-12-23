---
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
- [supersedes] @effective:2099-01-01 The window becomes 45 days, replacing [[Refund window#^d7e2abc9b87a]] #stated (by:claude-code@d27ebabf 2026-11-29) src:[[Pricing review 2026-11-28]] @m4 (2026-11-28)

## Relations

- applies_to [[Payments Platform]]
