// How far notes move between two layouts of the same map (issue 423: stable layout
// during updates). Distances are in world units, which are CSS pixels at zoom 1.

import { percentile } from './stats';

export interface Place {
  x: number;
  y: number;
  /** The disc's radius at zoom 1. */
  r: number;
}

export interface Displacement {
  /** Notes in both layouts. */
  compared: number;
  /** Of those, the notes whose centre moved by more than `epsilon`. */
  moved: number;
  /** Of those, the notes that moved by more than their own radius: off their old place. */
  movedOffPlace: number;
  /** Distance moved, over every compared note (0 for one that stayed). */
  median: number;
  p95: number;
  max: number;
  /** Notes only in the second layout, and only in the first. */
  added: number;
  removed: number;
}

/** Compares where the notes of `before` are in `after`. */
export function displacement(
  before: ReadonlyMap<string, Place>,
  after: ReadonlyMap<string, Place>,
  epsilon = 0.5,
): Displacement {
  const distances: number[] = [];
  let moved = 0;
  let movedOffPlace = 0;
  let removed = 0;
  for (const [key, was] of before) {
    const now = after.get(key);
    if (!now) {
      removed += 1;
      continue;
    }
    const d = Math.hypot(now.x - was.x, now.y - was.y);
    distances.push(d);
    if (d > epsilon) moved += 1;
    if (d > was.r) movedOffPlace += 1;
  }
  let added = 0;
  for (const key of after.keys()) if (!before.has(key)) added += 1;
  distances.sort((a, b) => a - b);
  const round = (value: number) => (Number.isFinite(value) ? Math.round(value * 10) / 10 : 0);
  return {
    compared: distances.length,
    moved,
    movedOffPlace,
    median: round(percentile(distances, 0.5)),
    p95: round(percentile(distances, 0.95)),
    max: round(distances[distances.length - 1] ?? 0),
    added,
    removed,
  };
}
