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

Use one **current viewer's** snapshot. Supply one representative observation per
visible note, keyed by vault and path, with its own title, locator, provenance
and stamp from detailed reads. Include readable source notes. An undated note
can be an intermediate. Pass the same viewer's graph edges. Edges to absent
notes never establish visibility. Rebuild the inputs after permissions or
identity change. There is no access check here beyond this allowlist.

Only use complete snapshots for claims about coverage. Missing edges can hide
a direct relationship or make a hub look specific. Templates and stable import
identities are optional caller annotations. Without them, identical checksums
collapse repeats but edited imports and unmarked templates may slip through.
Concepts are optional subject labels supplied locally. Titles and raw prose
do not produce matches. Homonyms can still coincide.

A focus needs a full recording day. The older endpoint must predate it by
at least 90 days or belong to a different top folder or vault. These are
proxies for distance. Recording dates say nothing about when a decision
applies. Keep the endpoint provenance visible. An established path records
**note-level** links only. Relevance to the selected passage is always inferred.

## Ranking

- Skip cut records, templates, the focus and direct neighbours in either direction.
  Keep one result per original. Break score ties by vault and path.
- Give a shared citation 6 points and a directed two-hop chain 4. Keep only
  the strongest path. Subtract one point for each extra neighbour of the
  intermediate beyond two. Ignore intermediates above three neighbours and
  subtract two points for an endpoint above three.
- Add one point per distinct shared rare label, up to three. Ignore labels
  over 80 UTF-16 units. A rare label occurs on at most a fifth of originals
  (threshold rounded down and clamped to 2–8). With no path require two rare
  labels. Return only positive scores.
- Above 2,000 notes, 20,000 edges or 16 labels per note, return `over-budget`
  with no suggestions. A missing or undated focus gives `no-focus`.
  Build adjacency once, walk at most three neighbours per intermediate,
  and sort candidates. For bounded fields this takes O(E + N log N) time and
  O(E + N) space for E edges and N notes.

## Reproduce

From `ui/` after `npm ci`, run
`npm test -- src/briefing/bridges --reporter=verbose --silent=false`.
The first case adapts the Tickets → Seating → Capacity question in
[eval/impact](../../../../eval/impact/README.md) with invented recording days.
The last checks the exact top three against a fixed synthetic answer, then
prints median and p95 over 25 warm runs, excluding data loading and rendering.
This measures the fixture only. It cannot estimate relevance in a real vault.
