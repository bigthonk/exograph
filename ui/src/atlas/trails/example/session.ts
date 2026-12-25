// An invented session for the tests and the example page: a search, a read, a walk to a
// linked note, a read of it, and a write grounded in both. Every name is made up.

import type { ApiClient } from '../../../api/client';
import type { Link, LinksResult, NoteLoc } from '../../../api/generated';
import { finishedCall } from '../../../live/fixture';
import type { LiveEvent } from '../../../live/types';
import type { FiringPlace } from '../../firing';
import { placeKey, type Linked, type Project } from '../types';

export const TEAM = 'team/garden';
const note = (path: string) => ({ kind: 'note', vault: TEAM, note: path });

export const FROST = note('frost-dates.md');
export const SEEDS = note('seed-order.md');
export const BEDS = note('raised-beds.md');
export const PLAN = note('spring-plan.md');
/** Linked to nothing. */
export const TOOLS = note('tool-shed.md');
export const LINE = 'a1b2c3d4e5f6';

export const SEARCH = finishedCall({ seq: 1, tool: 'search', touched: [FROST, SEEDS] });
/** What a read's answer links to is in `touched`; what was read is the subject alone. */
export const READ = finishedCall({ seq: 2, tool: 'read', subject: FROST, touched: [BEDS, TOOLS] });
export const LINKS = finishedCall({
  seq: 3,
  tool: 'links',
  subject: FROST,
  touched: [FROST, BEDS],
});
export const READ_LINKED = finishedCall({ seq: 4, tool: 'read', subject: BEDS });
export const WRITE = finishedCall({
  seq: 5,
  tool: 'note_append',
  subject: PLAN,
  write: { vault: TEAM, note: PLAN.note, line_ids: [LINE] },
});
export const SESSION: readonly LiveEvent[] = [SEARCH, READ, LINKS, READ_LINKED, WRITE];

const PLACES: ReadonlyArray<{ note: string; x: number; y: number }> = [
  { note: FROST.note, x: 150, y: 90 },
  { note: SEEDS.note, x: 90, y: 230 },
  { note: BEDS.note, x: 390, y: 120 },
  { note: PLAN.note, x: 300, y: 300 },
  { note: TOOLS.note, x: 530, y: 260 },
];
export const MAP = PLACES;

/** The invented map, seen by a camera at (x, y) with a zoom. */
export function projectOnMap(camera = { x: 0, y: 0, zoom: 1 }): Project {
  return (place) => {
    const at = PLACES.find((p) => place.vault === TEAM && p.note === place.note);
    if (!at) return { state: 'missing' };
    return {
      state: 'shown',
      x: (at.x - camera.x) * camera.zoom,
      y: (at.y - camera.y) * camera.zoom,
      r: 7 * camera.zoom,
    };
  };
}

/** The one relation the invented map draws. */
export const linkedOnMap: Linked = (a: FiringPlace, b: FiringPlace) => {
  const ends = [placeKey(a), placeKey(b)];
  return [FROST, BEDS].every(({ vault, note: path }) =>
    ends.includes(placeKey({ vault, note: path })),
  );
};

function loc(path: string): NoteLoc {
  return { vault: TEAM, note: path, checksum: `sha256:${'0'.repeat(64)}` };
}

/** What `links` answers for the written line: it was grounded in the two notes read. */
export const EVIDENCE: LinksResult = {
  more: false,
  edges: [FROST, BEDS].map((to): Link => ({
    kind: 'evidence',
    from: { ...loc(PLAN.note), line_id: LINE, lines: [3, 3] },
    to: loc(to.note),
    depth: 1,
  })),
};

/** A client that answers `links` with that evidence, and nothing else. */
export const evidenceClient = {
  call: () => Promise.resolve(EVIDENCE),
} as unknown as Pick<ApiClient, 'call'>;
