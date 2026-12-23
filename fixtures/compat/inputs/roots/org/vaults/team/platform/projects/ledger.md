---
title: Ledger
type: project
author: claude
tags: [ledger, money]
---
# Ledger

How the invented shop keeps its books. See [[Refund window]] and [[Payments Platform]].

## Observations

- [fact] An entry is posted through code://example.test/acme/ledger/src/account.rs#Account.post@2c30babd47645f7bf81fa48408782bb7a799ef1e #inferred (by:claude 2026-11-02) src:[[Ledger design review 2026-10-30]] @m1 (2026-10-30)
- [fact] The balance is read at code://example.test/acme/ledger/src/account/mod.rs#Account.balance@e36744bc59d6568198065664ecba391524eb0cc4 #inferred (by:claude 2026-11-02) (2026-11-02)
- [fact] A refund turns the sign in code://example.test/acme/ledger/src/refund.rs#refund@eabb4495ee8fb1ccd1cec3a27faf8ad903b542f7 #stated (by:claude 2026-11-02) src:[[Ledger design review 2026-10-30]] @m3 (2026-10-30)
- [fact] The refund code is unchanged since code://example.test/acme/ledger/src/refund.rs@e36744bc59d6568198065664ecba391524eb0cc4 #inferred (by:claude 2026-11-02) (2026-11-02)
- [rule] A quote cuts the half cent off #stated (by:claude 2026-11-02) src:[[Ledger design review 2026-10-30]] @m2 (2026-10-30)
- [fact] The limit is one line code://example.test/acme/ledger/src/lib.rs#L10-L12@e36744bc59d6568198065664ecba391524eb0cc4 #inferred (by:claude 2026-11-03) (2026-11-03)
- [fact] The limit was once here code://example.test/acme/ledger/src/lib.rs#L8@2c30babd47645f7bf81fa48408782bb7a799ef1e #inferred (by:claude 2026-11-03) (2026-11-03)
- [note] The whole ledger was read at code://example.test/acme/ledger@e36744bc59d6568198065664ecba391524eb0cc4 (by:claude 2026-11-03)
- [fact] The report was a script of its own code://example.test/acme/ledger/tools/report.py#Report.add@8c0b417fe2123e2e64df989a4626ceccf8a65002 #inferred (by:claude 2026-11-03) (2026-11-03)
- [fact] The web front asks code://example.test/acme/web/src/api.ts#LedgerApi.balance@9108db4c16 #inferred (by:claude 2026-11-04) (2026-11-04)
- [fact] An unknown commit pins code://example.test/acme/ledger/README.md@0123456789abcdef0123456789abcdef01234567 #hunch (by:claude 2026-11-04) (2026-11-04)
- [status] @effective[2026-10-01,2026-11-15) Entries are exported by hand #stated (by:alex 2026-11-05) (unsourced - owner fiat, chat 2026-11-05) (2026-11-05)
- [question] Who owns the café ☕ rate? (by:sam 2026-11-05)

## Relations

- depends_on [[Payments Platform]]
- decided_in [[Rounding]]
