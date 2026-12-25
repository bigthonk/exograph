# Discover an older idea

Given a passage the reader is looking at, find up to three older passages worth
checking. This module is local and read-only. The caller supplies the data and
chooses when to show results. It has no controls, motion, storage or network access.

```ts
import { rankBridges, type BridgeNote } from './bridges';

const tickets: BridgeNote = {
  title: 'Tickets',
  loc: { vault: 'org', note: 'tickets.md', checksum: 'sha256:' + 'a'.repeat(64), lines: [5, 5] },
  written: '2026-12-01',
  provenance: 'stated',
  concepts: ['seat allocation', 'fair hall'],
};
const seating: BridgeNote = {
  title: 'Seating trial',
  loc: { vault: 'org', note: 'trial.md', checksum: 'sha256:' + 'b'.repeat(64), lines: [6, 6] },
  written: '2025-11-10',
  provenance: 'inferred',
  concepts: ['fair hall', 'seat allocation'],
};
const result = rankBridges({ focus: tickets.loc, visible: [tickets, seating], edges: [] });
// One suggestion from subject labels alone. Its established path is null.
```

## Inputs and limits

Use a single snapshot for the current viewer. Supply one record per visible
note, keyed by vault and path. Choose a representative observation and use its
locator, provenance and stamp from detailed reads, along with the note title.
For a readable source with no observation, use its locator, null provenance
and no stamp. An undated note can only be an intermediate.
Pass the same viewer's graph edges. The graph omits `supersedes` and
`endorses`. Include the viewer's `links` results for note relations in both
directions as `links` to suppress those pairs too. Supplemental links affect
neighbour counts and direct exclusions only.
Edges to absent notes never establish visibility. Rebuild the inputs after permissions or
identity change. There is no access check here beyond this allowlist.

Only use complete snapshots for claims about coverage. Missing edges can hide
a direct relationship or make a hub look specific.
Cut and template notes are excluded even from degree counts. Templates and stable import
identities are optional caller annotations. Without them, identical checksums
collapse repeats but edited imports and unmarked templates may slip through.
Concepts are optional subject labels supplied locally. Titles and raw prose
do not produce matches. Homonyms can still coincide. Supply a consistent origin
for each checksum. One annotation covers all exact copies.

A focus needs a full recording day. The other passage must have been
recorded earlier. Require a gap of at least 90 days within the same top
folder and vault. A different top folder or vault counts as another project,
even a folder like `sources/`. These are proxies for distance. Recording dates say nothing about when a decision
applies. The ranker does not check for supersession. Check the current standing
of a suggestion before acting on it. Keep the endpoint provenance visible.
An established path records **note-level** links only. Relevance to the
selected passage is always inferred.

## Ranking

- Skip cut notes, templates, the focus and direct neighbours in either direction.
  Ignore repository anchors. A cut edge with intact endpoints counts towards
  degree and direct links only. Count neighbours by original across imports
  and keep one result per original. Break score ties by earliest recording,
  then vault and path.
- Give a shared citation 6 points and a directed two-hop chain 4. Keep only
  the strongest path. Subtract one point for each extra neighbour of the
  intermediate beyond two. Ignore intermediates above three neighbours and
  subtract two points if the older endpoint has more than three neighbours.
- Add one point per distinct shared rare label, up to three. Ignore labels
  over 80 UTF-16 units. A rare label occurs on at most a fifth of originals
  (threshold rounded down and clamped to 2–8). With no path require two rare
  labels. Return only positive scores.
- Above 2,000 notes, 20,000 graph edges and links combined or 16 labels per note, return `over-budget`
  with no suggestions. A missing, cut, template or undated focus gives `no-focus`.
  Build adjacency once, visit each qualifying intermediate's edges once,
  and sort candidates. For bounded fields this takes O(E + N log N) time and
  O(E + N) space for E edges and N notes.

## Reproduce

From `ui/` after `npm ci`, run
`npm test -- src/briefing/bridges --reporter=verbose --silent=false`.
The first case adapts the Tickets → Seating → Capacity question in
[eval/impact](../../../../eval/impact/README.md) with invented recording days.
In the original evaluation Capacity is an unstamped source. It can only be an
intermediate, so the unmodified dates yield no suggestion. The test checks that
case and also supplies a synthetic stamp for Capacity to exercise ranking.
The 1,000-note case checks the exact top three against a fixed synthetic answer, then
prints median and p95 over 25 warm runs, excluding data loading and rendering.
The last case times one dense snapshot at all three input limits.
These measurements cover the fixtures only. They cannot estimate relevance in a real vault.
