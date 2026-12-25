// What the map shows at one moment of a recap. A function of the plan and the time and of
// nothing else, so playing, scrubbing back and starting again all draw the same picture.

import { easeInOut } from '../../atlas/camera';
import { burstAt, type PlannedEdge, type Point, type RecapPlan } from './plan';

/** Was there before the night, changed in it, or is part of the burst playing. */
export type Tone = 'before' | 'changed' | 'now';

export interface FrameNote extends Point {
  id: string;
  /** How much of it has appeared, above 0 and up to 1. */
  grown: number;
  /** The lines added to it so far. */
  lines: number;
  tone: Tone;
}

export interface FrameEdge extends Pick<PlannedEdge, 'id' | 'from' | 'to' | 'control'> {
  /** How far along the curve it has come, above 0 and up to 1. */
  drawn: number;
  tone: Tone;
}

export interface RecapFrame {
  burst: number | null;
  notes: FrameNote[];
  edges: FrameEdge[];
  rings: Array<Point & { progress: number }>;
}

function progress(ms: number, { start, end }: { start: number; end: number }): number {
  if (ms >= end) return 1;
  return ms <= start ? 0 : (ms - start) / (end - start);
}

/**
 * The frame at `ms`. With `still` (reduced motion) nothing is caught on its way: a burst
 * is shown whole, as it looks when all of it has landed.
 */
export function frameAt(plan: RecapPlan, ms: number, still = false): RecapFrame {
  const burst = burstAt(plan, ms);
  const playing = burst === null ? undefined : plan.bursts[burst];
  const t = still && playing ? playing.end : ms;
  const tone = (of: number | null): Tone =>
    of === null ? 'before' : of === burst ? 'now' : 'changed';
  return {
    burst,
    notes: plan.notes.flatMap((note) => {
      const grown = easeInOut(progress(t, note));
      if (grown === 0) return [];
      const lines = note.lines.filter((line) => line.start < t);
      const last = lines.at(-1)?.burst ?? note.burst;
      return [{ id: note.id, x: note.x, y: note.y, grown, lines: lines.length, tone: tone(last) }];
    }),
    edges: plan.edges.flatMap(({ id, from, to, control, burst: of, ...span }) => {
      const drawn = easeInOut(progress(t, span));
      return drawn === 0 ? [] : [{ id, from, to, control, drawn, tone: tone(of) }];
    }),
    rings: plan.rings.flatMap(({ x, y, ...span }) => {
      const at = progress(t, span);
      return at === 0 || at === 1 ? [] : [{ x, y, progress: at }];
    }),
  };
}

/** The part of an edge's curve drawn so far: its own control point, and its head. */
export function drawnCurve({ from, control, to, drawn }: Omit<FrameEdge, 'id' | 'tone'>): {
  control: Point;
  head: Point;
} {
  const mix = (a: Point, b: Point) => ({
    x: a.x + (b.x - a.x) * drawn,
    y: a.y + (b.y - a.y) * drawn,
  });
  const first = mix(from, control);
  return { control: first, head: mix(first, mix(control, to)) };
}
