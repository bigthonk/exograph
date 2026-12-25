// The recap's timetable: which changes play together, and when each one starts and
// lands. Pure and made once, so any moment can be drawn from it alone (frame.ts).

import type { Bounds } from '../../atlas/layout';
import type { RecapChange, RecapGraph, RecapPlace } from './types';

/** The longest a recap plays at normal speed. */
export const RECAP_MS = 15_000;
/** The map as it was, before the first burst. */
const LEAD_MS = 800;
/** The map as it is now, after the last one. */
const TAIL_MS = 1_800;
/** More than this and a burst is over before it can be read. */
export const MAX_BURSTS = 8;
/** Changes less than this apart always play together. */
const QUIET_MS = 60_000;

export interface Point {
  x: number;
  y: number;
}

/** When something starts to appear, and when it is all there. */
interface Span {
  start: number;
  end: number;
}

export interface PlannedNote extends RecapPlace, Span {
  /** Added by a change; otherwise it was there before. */
  added: boolean;
  burst: number | null;
  /** The lines added to it. */
  lines: Array<{ start: number; burst: number }>;
}

export interface PlannedEdge extends Span {
  id: string;
  from: Point;
  to: Point;
  control: Point;
  /** The burst that adds it; null when no change does. */
  burst: number | null;
}

export type Counts = Record<RecapChange['kind'], number>;

export interface Burst extends Span {
  /** The earliest and latest instant of its changes; null when none has one. */
  first: number | null;
  last: number | null;
  /** Its changes, in the caller's order. */
  changes: RecapChange[];
}

export interface RecapPlan {
  duration: number;
  bursts: Burst[];
  notes: PlannedNote[];
  edges: PlannedEdge[];
  /** The ring where each change lands. */
  rings: Array<Point & Span>;
  bounds: Bounds;
  /** Every change once, in the caller's order. */
  changes: RecapChange[];
  /** The changes with no place, or an end with none. */
  hidden: ReadonlySet<RecapChange>;
  /** Changes left out because their id had come before. */
  repeated: number;
}

/** An instant in milliseconds; null for a day, a month or anything else less exact. */
export function instant(at: string): number | null {
  if (!/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(:\d{2}(\.\d+)?)?(Z|[+-]\d{2}:\d{2})$/.test(at)) return null;
  const ms = Date.parse(at);
  return Number.isNaN(ms) ? null : ms;
}

export function countKinds(changes: readonly RecapChange[]): Counts {
  const counts: Counts = { note: 0, observation: 0, edge: 0 };
  for (const change of changes) counts[change.kind] += 1;
  return counts;
}

/**
 * Where to cut a night into bursts. `times` never go down. Each cut is the one that best
 * separates the times on its two sides (Ward's criterion), so long pauses are cut first
 * and an even stream of writes is cut into even parts. Returns the first index of each.
 */
function cut(times: readonly number[]): number[] {
  const origin = times[0] ?? 0;
  const sums = [0];
  for (const time of times) sums.push((sums.at(-1) ?? 0) + (time - origin));
  const mean = (from: number, to: number) => ((sums[to] ?? 0) - (sums[from] ?? 0)) / (to - from);
  const starts = [0];
  while (starts.length < MAX_BURSTS) {
    let best = 0;
    let at = 0;
    starts.forEach((from, k) => {
      const to = starts[k + 1] ?? times.length;
      for (let i = from + 1; i < to; i++) {
        if ((times[i] ?? 0) - (times[i - 1] ?? 0) < QUIET_MS) continue;
        const apart = mean(i, to) - mean(from, i);
        const gain = (((i - from) * (to - i)) / (to - from)) * apart * apart;
        if (gain > best) {
          best = gain;
          at = i;
        }
      }
    });
    if (at === 0) break;
    starts.push(at);
    starts.sort((a, b) => a - b);
  }
  return starts;
}

function planBursts(changes: RecapChange[]): Burst[] {
  if (changes.length === 0) return [];
  const instants = changes.map((change) => instant(change.at));
  // The caller's order stands: a change with no exact time, or an earlier one than the
  // change before it, plays with that one.
  let latest = instants.find((at) => at !== null) ?? 0;
  const times = instants.map((at) => (latest = Math.max(latest, at ?? latest)));
  const starts = cut(times);
  const groups = starts.map((from, k) => {
    const to = starts[k + 1] ?? changes.length;
    const known = instants.slice(from, to).filter((at) => at !== null);
    return {
      changes: changes.slice(from, to),
      first: known.length ? known.reduce((a, b) => Math.min(a, b)) : null,
      last: known.length ? known.reduce((a, b) => Math.max(a, b)) : null,
    };
  });
  // A fuller burst gets more time, and together they never take more than there is.
  const wanted = groups.map((group) => 1_800 + 20 * Math.min(400, group.changes.length));
  const total = wanted.reduce((a, b) => a + b, 0);
  const scale = Math.min(1, (RECAP_MS - LEAD_MS - TAIL_MS) / total);
  let end = LEAD_MS;
  return groups.map((group, k) => {
    const start = end;
    end += Math.floor((wanted[k] ?? 0) * scale);
    return { ...group, start, end };
  });
}

/** Each of `items` with a start between `from` and `to` of its burst, one after another. */
function stagger<T>(items: readonly T[], burst: Burst, from: number, to: number) {
  const length = burst.end - burst.start;
  return items.map((item, i) => {
    const along = items.length > 1 ? i / (items.length - 1) : 0;
    return { item, start: burst.start + length * (from + (to - from) * along), length };
  });
}

/** The bend of a link, as the Atlas draws a new one: to the right of its direction. */
function controlOf(a: Point, b: Point): Point {
  return {
    x: (a.x + b.x) / 2 - (b.y - a.y) * 0.12,
    y: (a.y + b.y) / 2 + (b.x - a.x) * 0.12,
  };
}

const placeable = (place: Point) => Math.abs(place.x) < 1e9 && Math.abs(place.y) < 1e9;

export function planRecap(given: readonly RecapChange[], graph?: RecapGraph): RecapPlan {
  const seen = new Set<string>();
  const changes = given.filter((change) => {
    const key = `${change.kind} ${change.id}`;
    return !seen.has(key) && seen.add(key);
  });
  const bursts = planBursts(changes);
  const hidden = new Set<RecapChange>();
  const notes = new Map<string, PlannedNote>();
  const rings: RecapPlan['rings'] = [];

  // One place for each note: the graph's, else the first a change gives.
  const noteAt = (place: RecapPlace | null): PlannedNote | null => {
    if (!place) return null;
    const known = notes.get(place.id);
    if (known || !placeable(place)) return known ?? null;
    const note = { ...place, start: 0, end: 0, added: false, burst: null, lines: [] };
    notes.set(place.id, note);
    return note;
  };
  for (const place of graph?.notes ?? []) noteAt(place);

  bursts.forEach((burst, k) => {
    const added = burst.changes.flatMap((change) => {
      if (change.kind !== 'note') return [];
      const note = noteAt(change.place);
      if (!note) hidden.add(change);
      return note ? [note] : [];
    });
    for (const { item: note, start, length } of stagger(added, burst, 0, 0.25)) {
      if (note.added) continue;
      Object.assign(note, { added: true, burst: k, start, end: start + length * 0.2 });
      rings.push({ x: note.x, y: note.y, start, end: start + length * 0.35 });
    }
  });

  // A line or a link that was written before its note was plays once the note is there.
  const later: Array<Array<{ note: PlannedNote } | { id: string; ends: PlannedNote[] }>> =
    bursts.map(() => []);
  // Never drawn from the graph: one that is hidden here would show its ends after all.
  const changedEdges = new Set<string>();
  bursts.forEach((burst, k) => {
    for (const change of burst.changes) {
      if (change.kind === 'note') continue;
      if (change.kind === 'observation') {
        const note = noteAt(change.place);
        if (note) later[Math.max(k, note.burst ?? 0)]?.push({ note });
        else hidden.add(change);
        continue;
      }
      changedEdges.add(change.id);
      // Both ends or nothing: one end alone would say that a hidden note is linked to it.
      const known = (place: RecapPlace | null) =>
        place !== null && (notes.has(place.id) || placeable(place));
      const from = known(change.from) && known(change.to) ? noteAt(change.from) : null;
      const to = from && noteAt(change.to);
      if (from && to) {
        later[Math.max(k, from.burst ?? 0, to.burst ?? 0)]?.push({
          id: change.id,
          ends: [from, to],
        });
      } else hidden.add(change);
    }
  });

  const edges: PlannedEdge[] = [];
  const edge = (id: string, from: Point, to: Point, span: Span, burst: number | null) => {
    edges.push({ id, from, to, control: controlOf(from, to), ...span, burst });
  };
  for (const { id, from, to } of graph?.edges ?? []) {
    const a = notes.get(from);
    const b = notes.get(to);
    if (!a || !b || changedEdges.has(id)) continue;
    edge(id, a, b, { start: Math.max(a.start, b.start), end: Math.max(a.end, b.end) }, null);
  }
  bursts.forEach((burst, k) => {
    for (const { item, start, length } of stagger(later[k] ?? [], burst, 0.25, 0.5)) {
      if ('note' in item) {
        const { note } = item;
        note.lines.push({ start, burst: k });
        rings.push({ x: note.x, y: note.y, start, end: start + length * 0.35 });
        continue;
      }
      const [from, to] = item.ends;
      if (!from || !to) continue;
      const lands = start + length * 0.3;
      edge(item.id, from, to, { start, end: lands }, k);
      rings.push({ x: to.x, y: to.y, start: lands, end: lands + length * 0.18 });
    }
  });

  const points = [...notes.values(), ...edges.map((e) => e.control)];
  const reach = (pick: (p: Point) => number, best: (a: number, b: number) => number) =>
    points.length ? points.map(pick).reduce((a, b) => best(a, b)) : 0;
  return {
    duration: bursts.length ? (bursts.at(-1)?.end ?? 0) + TAIL_MS : 0,
    bursts,
    notes: [...notes.values()],
    edges,
    rings,
    bounds: {
      minX: reach((p) => p.x, Math.min),
      minY: reach((p) => p.y, Math.min),
      maxX: reach((p) => p.x, Math.max),
      maxY: reach((p) => p.y, Math.max),
    },
    changes,
    hidden,
    repeated: given.length - changes.length,
  };
}

/** The burst playing at `ms`; null before the first and after the last. */
export function burstAt(plan: RecapPlan, ms: number): number | null {
  const at = plan.bursts.findIndex((burst) => burst.start <= ms && ms < burst.end);
  return at === -1 ? null : at;
}

/** The stop that stands for `ms` when nothing moves: its burst's start, or either end. */
export function stopAt(plan: RecapPlan, ms: number): number {
  const burst = burstAt(plan, ms);
  if (burst !== null) return plan.bursts[burst]?.start ?? 0;
  return ms < (plan.bursts[0]?.start ?? 0) ? 0 : plan.duration;
}

/** Where the next burst starts, or the end. */
export function nextStop(plan: RecapPlan, ms: number): number {
  return plan.bursts.find((burst) => burst.start > ms)?.start ?? plan.duration;
}

/** Where the burst before `ms` starts, or the beginning. */
export function previousStop(plan: RecapPlan, ms: number): number {
  return plan.bursts.findLast((burst) => burst.start < ms)?.start ?? 0;
}
