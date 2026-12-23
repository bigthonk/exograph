---
title: Export service handoff
type: handoff
derived: true
author: scout
created: 2026-12-23
---
# Export service handoff

## Observations

- [status] The export service builds a customer's photo archive and mails a download link #inferred (by:scout@501c49ae 2026-12-23) src:[[Export walkthrough 2026-12-09]] @m1 (2026-12-09)
- [fact] One worker takes jobs from the queue in the order customers asked for them #inferred (by:scout@501c49ae 2026-12-23) src:[[Export walkthrough 2026-12-09]] @m1 (2026-12-09)
- [fact] A job of more than 2,000 photos is split into parts of 500 photos each #inferred (by:scout@501c49ae 2026-12-23) src:[[Export walkthrough 2026-12-09]] @m2 (2026-12-09)
- [decision] Finished exports are kept for 30 days #stated (by:scout@501c49ae 2026-12-23) (unsourced - owner fiat, Alice, planning call of 2026-11-03) (2026-11-03)
- [fact] The download link is signed and stops working when its export is deleted #inferred (by:scout@501c49ae 2026-12-23) src:[[Export walkthrough 2026-12-09]] @m3 (2026-12-09)
- [rule] Never mail a second link for the same export, reuse the first one #stated (by:scout@501c49ae 2026-12-23) (unsourced - owner fiat, Alice, planning call of 2026-11-03) (2026-11-03)
- [fact] The disk alert fires at 80 percent and has fired twice since the start of December #stated (by:scout@501c49ae 2026-12-23) src:[[Export review 2026-12-08]] @m1 (2026-12-09)
- [fact] Customers download an export within two or three days and almost never later #stated (by:scout@501c49ae 2026-12-23) src:[[Export review 2026-12-08]] @m2 (2026-12-09)
- [supersedes] Finished exports are kept for 14 days, replacing [[Export service handoff#^253b58882c5a]] #stated (by:scout@501c49ae 2026-12-23) src:[[Export review 2026-12-08]] @m3 (2026-12-08)
- [fact] A customer whose export was deleted can start the same export again #stated (by:scout@501c49ae 2026-12-23) src:[[Export review 2026-12-08]] @m4 (2026-12-08)
- [question] How long to keep the audit log is open until the accountant answers #stated (by:scout@501c49ae 2026-12-23) src:[[Export review 2026-12-08]] @m5 (2026-12-08)
- [status] The cleanup job runs every night at 02:30 and deletes one batch of 200 exports #inferred (by:scout@501c49ae 2026-12-23) src:[[Export walkthrough 2026-12-09]] @m4 (2026-12-09)
- [risk] A cleanup batch that fails halfway leaves files that no export points to #hunch (by:scout@501c49ae 2026-12-23) src:[[Export walkthrough 2026-12-09]] @m4 (2026-12-09)
- [fact] The retry button in the admin page puts a failed job at the end of the queue #inferred (by:scout@501c49ae 2026-12-23) src:[[Export walkthrough 2026-12-09]] @m5 (2026-12-09)
- [fact] Photos in the HEIC format are converted to JPEG before they are packed #inferred (by:scout@501c49ae 2026-12-23) src:[[Export walkthrough 2026-12-09]] @m2 (2026-12-09)
- [status] The conversion step takes about two thirds of the time of a large job #inferred (by:scout@501c49ae 2026-12-23) src:[[Export walkthrough 2026-12-09]] @m2 (2026-12-09)
- [risk] Two workers at once would mail the parts of one export out of order #hunch (by:scout@501c49ae 2026-12-23) src:[[Export walkthrough 2026-12-09]] @m1 (2026-12-09)
- [todo] Move the size of a cleanup batch from the code to the settings page #inferred (by:scout@501c49ae 2026-12-23) src:[[Export walkthrough 2026-12-09]] @m4 (2026-12-09)
- [todo] Add a counter of deleted exports to the weekly report #inferred (by:scout@501c49ae 2026-12-23) src:[[Export walkthrough 2026-12-09]] @m6 (2026-12-09)
- [fact] The weekly report is mailed on Monday morning to everybody at the shop #inferred (by:scout@501c49ae 2026-12-23) src:[[Export walkthrough 2026-12-09]] @m6 (2026-12-09)
- [status] The tests for the split of large jobs pass, the tests for conversion are not written #inferred (by:scout@501c49ae 2026-12-23) src:[[Export walkthrough 2026-12-09]] @m8 (2026-12-09)
- [todo] Write the conversion tests with the three sample photos in the test folder #inferred (by:scout@501c49ae 2026-12-23) src:[[Export walkthrough 2026-12-09]] @m8 (2026-12-09)
- [fact] The mail provider refuses more than 100 messages a minute #inferred (by:scout@501c49ae 2026-12-23) src:[[Export walkthrough 2026-12-09]] @m7 (2026-12-09)
- [status] No customer is waiting for an export at the time of this handoff #inferred (by:scout@501c49ae 2026-12-23) src:[[Export walkthrough 2026-12-09]] @m9 (2026-12-09)

## Relations

- part_of [[Photo storage]]
