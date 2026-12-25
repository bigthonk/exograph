// What the overlay draws at one moment: a pure picture of the steps, the clock and where
// the places are now, apart from one memory, the pulses each region has had. A step keeps
// its timing while the camera moves, as places are projected again for every frame.
//
// A stroke between two places is drawn for two kinds of step only: a `links` call, to a
// place the map holds a link to, and a write, to what `links` gave as its evidence. Two
// calls that came one after the other are never joined.

import type { FiringPlace, PulseKind } from '../firing';
import { placeKey, regionOf, type Linked, type Project, type TrailStep } from './types';

/** At most this many pulses a second in one region, as the atlas engine (spec 8.6). */
export const PULSES_PER_SECOND = 3;
/** At most this many strokes for one step. The text names every place. */
export const MAX_STROKES = 12;
/** Search hits show in the order of their rank, this far apart. */
const RANK_MS = 70;
const FADE_MS = 500;
/** How long the ring at the end of a stroke takes to open. */
const ARRIVAL_MS = 900;

/**
 * How each kind moves, in ms: `draw` until the stroke or the ring is whole, `last` until
 * it is gone. Strokes stay for seconds after they arrive, so that they can be followed.
 */
export const TIMING: Readonly<Record<PulseKind, { draw: number; last: number }>> = {
  hit: { draw: 700, last: 700 },
  read: { draw: 500, last: 1800 },
  traverse: { draw: 700, last: 4500 },
  write: { draw: 300, last: 1800 },
  evidence: { draw: 1100, last: 6500 },
  refused: { draw: 0, last: 1400 },
};
/** Reduced motion: a ring is a still outline for this long (spec 10). */
export const STILL_MS = 2000;

interface Point {
  x: number;
  y: number;
}

/** A quadratic curve. */
export interface Curve {
  from: Point;
  bend: Point;
  to: Point;
}

interface Base {
  /** Stable from frame to frame. */
  key: string;
  kind: PulseKind;
  opacity: number;
}

export type Mark =
  /** A ring round a place; `sweep` is how much of it is drawn. */
  | (Base & { shape: 'ring'; x: number; y: number; r: number; sweep: number })
  /** A connection, as far as it has been drawn; `head` is its moving end. */
  | (Base & { shape: 'stroke'; curve: Curve; head: Point | null })
  /** A short tick at a place shown: the step also has an end that is not drawn. */
  | (Base & { shape: 'stub'; x: number; y: number; r: number; why: 'missing' | 'refused' });

export interface View {
  project: Project;
  linked: Linked;
  /** Reduced motion. */
  still: boolean;
}

export interface Frame {
  marks: Mark[];
  /** Whether a later frame can differ, so that one is needed. */
  active: boolean;
}

const clamp = (v: number) => Math.max(0, Math.min(1, v));
const ease = (v: number) => v * v * (3 - 2 * v);
const mix = (a: Point, b: Point, t: number): Point => ({
  x: a.x + (b.x - a.x) * t,
  y: a.y + (b.y - a.y) * t,
});

/** The part of a curve from `t0` to `t1`. */
function part({ from, bend, to }: Curve, t0: number, t1: number): Curve {
  const at = (s: number, t: number) => mix(mix(from, bend, s), mix(bend, to, s), t);
  return { from: at(t0, t0), bend: at(t0, t1), to: at(t1, t1) };
}

/** The curve between two places, from rim to rim, as far as `t`. */
function between(a: Point & { r: number }, b: Point & { r: number }, bow: number, t: number) {
  const dx = b.x - a.x;
  const dy = b.y - a.y;
  const whole: Curve = {
    from: { x: a.x, y: a.y },
    bend: { x: (a.x + b.x) / 2 - dy * bow, y: (a.y + b.y) / 2 + dx * bow },
    to: { x: b.x, y: b.y },
  };
  const length = Math.hypot(dx, dy);
  const rims = a.r + b.r + 8;
  const start = length > rims ? (a.r + 4) / length : 0;
  const end = length > rims ? 1 - (b.r + 4) / length : 1;
  return part(whole, start, start + (end - start) * t);
}

export class TrailPainter {
  private readonly log = new Map<string, number[]>();
  /** By step, when the ring of each place shown opens after it; null over the limit. */
  private admitted = new Map<string, Map<string, number | null>>();

  /**
   * How long after the step the ring of `place` opens, or null when it does not: decided
   * once, when the place first shows. `wait` is for the end of a stroke, which counts for
   * when the stroke arrives, so no second has more than PULSES_PER_SECOND rings, whatever
   * order they were decided in.
   */
  private opening(
    step: TrailStep,
    place: FiringPlace,
    now: number,
    wait: number | 'by rank',
    lasts: number,
  ): number | null {
    const mine = this.admitted.get(step.id) ?? new Map<string, number | null>();
    this.admitted.set(step.id, mine);
    const key = placeKey(place);
    const known = mine.get(key);
    if (known !== undefined) return known;
    const before = [...mine.values()].filter((opens) => opens !== null).length;
    const after = wait === 'by rank' ? before * RANK_MS : wait;
    // It came onto the map after its ring would have closed: it takes no pulse.
    if (step.at + after + lasts <= now) return null;
    const region = regionOf(place);
    const kept = (this.log.get(region) ?? []).filter((t) => now - t < 1000);
    const opens = Math.max(now, step.at + after);
    const free = kept.filter((t) => Math.abs(opens - t) < 1000).length < PULSES_PER_SECOND;
    if (free) kept.push(opens);
    this.log.set(region, kept);
    mine.set(key, free ? after : null);
    return free ? after : null;
  }

  frame(steps: readonly TrailStep[], now: number, view: View): Frame {
    const marks: Mark[] = [];
    let active = false;
    for (const step of steps) {
      const { kind } = step.pulse;
      const joins = kind === 'traverse' || kind === 'evidence';
      const last = view.still && !joins ? STILL_MS : TIMING[kind].last;
      const late = view.still || kind !== 'hit' ? 0 : step.pulse.places.length * RANK_MS;
      if (now - step.at >= last + late) continue;
      active = true;
      this.draw(step, now, view, marks);
    }
    const kept = new Set(steps.map((step) => step.id));
    for (const id of this.admitted.keys()) if (!kept.has(id)) this.admitted.delete(id);
    return { marks, active };
  }

  private draw(step: TrailStep, now: number, view: View, marks: Mark[]) {
    const { kind, places, from } = step.pulse;
    const { still } = view;
    const { draw, last } = TIMING[kind];
    const joins = kind === 'traverse' || kind === 'evidence';
    const origin = joins && from ? view.project(from) : null;
    const originKey = from ? placeKey(from) : null;
    const stubs = new Set<string>();
    let strokes = 0;

    const stub = (at: Point & { r: number }, place: FiringPlace, why: 'missing' | 'refused') => {
      const key = `${step.id}/${placeKey(place)}/${why}`;
      if (stubs.has(key)) return;
      stubs.add(key);
      const { x, y, r } = at;
      marks.push({ key, kind, shape: 'stub', x, y, r, why, opacity: this.fade(step, now, still) });
    };

    for (const place of places) {
      const key = placeKey(place);
      // `links` lists the note it started from among the places it touched.
      if (joins && key === originKey) continue;
      const at = view.project(place);
      if (at.state !== 'shown') {
        if (from && origin?.state === 'shown') stub(origin, from, at.state);
        continue;
      }
      if (origin && origin.state !== 'shown') stub(at, place, origin.state);

      const joined =
        from !== undefined &&
        origin?.state === 'shown' &&
        (kind === 'evidence' || (kind === 'traverse' && view.linked(from, place)));
      // Past the number of strokes a place is left to the text: a ring alone would say that
      // it was reached without a link.
      if (joined && strokes >= MAX_STROKES) continue;
      const wait = still ? 0 : joined ? draw : kind === 'hit' ? 'by rank' : 0;
      const lasts = still ? STILL_MS : joins ? ARRIVAL_MS : last;
      const opens = this.opening(step, place, now, wait, lasts);
      const age = now - step.at;
      if (joined) {
        strokes += 1;
        // Over the region's limit, a stroke is whole at once and nothing moves.
        const t = still || opens === null ? 1 : ease(clamp(age / draw));
        const curve = between(origin, at, kind === 'evidence' ? 0.2 : 0.1, t);
        marks.push({
          key: `${step.id}/${key}/stroke`,
          kind,
          shape: 'stroke',
          curve,
          head: t < 1 ? curve.to : null,
          opacity: this.fade(step, now, still),
        });
      }
      if (opens === null) continue;
      const ring = this.ring(kind, at, age - opens, still, lasts);
      if (ring) marks.push({ key: `${step.id}/${key}/ring`, kind, shape: 'ring', ...ring });
    }
  }

  /** How much of a stroke, or of its stub, is still there. */
  private fade(step: TrailStep, now: number, still: boolean): number {
    if (still) return 1;
    return clamp((TIMING[step.pulse.kind].last - (now - step.at)) / FADE_MS);
  }

  private ring(
    kind: PulseKind,
    { x, y, r }: Point & { r: number },
    age: number,
    still: boolean,
    last: number,
  ) {
    if (age < 0 || age >= last) return null;
    if (still) return { x, y, r: r + 5, sweep: 1, opacity: 1 };
    const end = clamp((last - age) / FADE_MS);
    // A read is drawn round its note once and stays. A refusal does not move.
    if (kind === 'read') {
      return { x, y, r: r + 5, sweep: ease(clamp(age / TIMING.read.draw)), opacity: end };
    }
    if (kind === 'refused') return { x, y, r: r + 5, sweep: 1, opacity: end };
    if (kind === 'write') {
      const grown = ease(clamp(age / TIMING.write.draw));
      return { x, y, r: r + 2 + 4 * grown, sweep: 1, opacity: end };
    }
    // Hits, and the ends of strokes, open once and are gone.
    const t = age / last;
    return { x, y, r: r + 3 + 15 * t, sweep: 1, opacity: 1 - t };
  }
}
