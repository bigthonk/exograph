---
title: Queue notes
type: project
author: alex
---
# Queue notes

Mostly written after walks. Tamarind.

## Observations

- [decision] One worker drains the release queue #stated (by:alex 2026-10-02) src:[[Queue review 2026-10-02]] @m2 (2026-10-02)
- [supersedes] Two workers drain the release queue, one per region [[Queue notes#^40d02c5c4c82]] #stated (by:helper 2026-11-12) src:[[Queue review 2026-11-12]] @m3 (2026-11-12)
- [decision] A failed job is tried three times, then parked #stated (by:alex 2026-11-12) src:[[Queue review 2026-11-12]] @m5 src:[[Walk with Robin]] @m1 (2026-11-12)
- [rule] Nobody drains the queue by hand on a Friday #stated (by:alex 2026-11-13) (unsourced - owner fiat, release retro 2026-11-13) (2026-11-13)
- [risk] The parked jobs may pile up over a holiday #hunch (by:helper 2026-11-14) src:[[Queue review 2026-11-12]] (2026-11-14)
- [fact] The queue console opens with password: marzipan-lantern-7 #stated (by:alex 2026-11-14) (unsourced - owner fiat, release retro 2026-11-13) (2026-11-14)
- [fact] Robin asked for the second region, see [[Moving away]] #stated (by:alex 2026-11-15) src:[[Queue review 2026-11-12]] @m6 (2026-11-15)
- [fact] The replay script is in /home/alex/quince/replay.sh #stated (by:alex 2026-11-15) src:[[Queue review 2026-11-12]] @m7 (2026-11-15)
- [idea] Ask for a raise before the queue goes live #stated (by:alex 2026-11-16) (unsourced - owner fiat, note to self) (2026-11-16)

## Relations

- depends_on [[Moving away]]
