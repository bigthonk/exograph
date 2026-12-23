---
title: Tern
type: project
derived: true
author: mira
---
# Tern

Tern is the tablet app the survey team counts nests with. Mira leads it. Ask Jonas
about the boats.

## Observations

- [decision] Counts sync when the tablet is back on the boat's network, never over mobile data #stated (by:mira 2026-11-03) src:[[Tern kickoff]] @m1 (2026-11-03)
- [rejected] Syncing over mobile data would drain the tablets before the afternoon transect off Sørvágur #stated (by:mira 2026-11-03) src:[[Tern kickoff]] @m2 (2026-11-03)
- [next] Load test the sync with 500 queued counts #stated (by:mira 2026-11-03) src:[[Tern kickoff]] @m4 (2026-11-03)
- [question] Who signs off a count that was edited after it synced? #stated (by:jonas 2026-11-05) src:[[Tern kickoff]] @m5 (2026-11-05)
- [file] Queued counts are written by code://example.test/tidewater/tern/src/queue.rs#L20-L48@0123456789abcdef0123456789abcdef01234567 #stated (by:jonas 2026-11-05) (2026-11-05)
- [todo] Raise the retry limit to ten #inferred (by:wren 2026-11-06) src:[[Tern kickoff]] @m3 (2026-11-06)
- [supersedes] Rehearse a full day offline on the spare tablet before any load test [[Tern#^af4ef2ae67c7]] #stated (by:mira 2026-11-12) (unsourced - owner fiat, standup 2026-11-12) (2026-11-12)
- [fact] The spare tablet is kept in the harbour office, with [[Gannet]]'s ringing kit #stated (by:jonas 2026-11-13) (unsourced - owner fiat, standup 2026-11-12) (2026-11-13)
- [contradiction] The boat's network drops in the outer harbour, so a sync there cannot be assumed [[Tern#^238b7c258a84]] #stated (by:jonas 2026-11-14) (unsourced - owner fiat, trip report 2026-11-14) (2026-11-14)
- [next] @effective:2027-01-11 Book the January boat days #stated (by:mira 2026-11-12) (unsourced - owner fiat, standup 2026-11-12)

## Relations

- depends_on [[Gannet]]
