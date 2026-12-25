// How the idle map breathes: each note's ink fades a little towards the map's ground and
// comes back, slowly, out of step with its neighbours. Nothing travels, grows or rings, as a live call does
// (render.ts, LivePulse), and no colour is used but the map's own ground.
//
// The picture depends only on the marks and the time since the breath began. Nothing is
// carried from one frame to the next, so nothing can drift.

import type { Camera, Viewport } from '../camera';
import { hashString } from '../hash';
import type { Mark } from './marks';

/** One breath of one note, in and out. */
export const PERIOD_MS = 9000;
/** The breath deepens from nothing over this long, so that it never starts with a jump. */
export const FADE_IN_MS = 2000;
/**
 * The most of the ground's colour ever laid over a note: #141414 becomes #484848 on white,
 * and #eef0f4 becomes #bdbfc3 on the dark map. Both keep a contrast of more than 7 to 1.
 */
export const AMPLITUDE = 0.22;
/** Notes breathe in this many groups, so a frame is as many fills, however many notes. */
export const PHASES = 12;

export interface Breath {
  camera: Camera;
  viewport: Viewport;
  dpr: number;
  /** The colour behind the notes. */
  ground: string;
  /** The notes' ink by phase, in world units; null where a phase has no note. */
  phases: ReadonlyArray<Path2D | null>;
  /** Zoomed out far enough, some notes lie over others. */
  overlapping: boolean;
}

/** Whether any two marks touch: each is held against those that begin before it ends. */
function overlap(marks: readonly Mark[]): boolean {
  const sorted = [...marks].sort((a, b) => a.x - a.r - (b.x - b.r));
  return sorted.some((a, i) => {
    for (let j = i + 1; j < sorted.length; j++) {
      const b = sorted[j];
      if (!b || b.x - b.r > a.x + a.r) return false;
      if (Math.hypot(a.x - b.x, a.y - b.y) < a.r + b.r) return true;
    }
    return false;
  });
}

export function makeBreath(
  marks: readonly Mark[],
  view: Omit<Breath, 'phases' | 'overlapping'>,
): Breath {
  const phases = Array.from<Path2D | null>({ length: PHASES }).fill(null);
  for (const { key, x, y, r } of marks) {
    const path = (phases[hashString(key) % PHASES] ??= new Path2D());
    path.moveTo(x + r, y);
    path.arc(x, y, r, 0, Math.PI * 2);
  }
  return { ...view, phases, overlapping: overlap(marks) };
}

/** How much of the ground lies over the notes of a phase, `elapsed` ms into a breath. */
export function veil(phase: number, elapsed: number): number {
  const turn = elapsed / PERIOD_MS + phase / PHASES;
  const depth = (1 - Math.cos(turn * Math.PI * 2)) / 2;
  return AMPLITUDE * depth * Math.min(1, Math.max(0, elapsed / FADE_IN_MS));
}

/** Takes everything off the layer's canvas. */
export function clear(ctx: CanvasRenderingContext2D) {
  ctx.setTransform(1, 0, 0, 1, 0, 0);
  ctx.clearRect(0, 0, ctx.canvas.width, ctx.canvas.height);
}

/** Paints the layer as it is `elapsed` ms into a breath. The canvas is transparent elsewhere. */
export function paintBreath(ctx: CanvasRenderingContext2D, breath: Breath, elapsed: number) {
  const { camera, viewport, dpr } = breath;
  clear(ctx);
  const scale = dpr * camera.zoom;
  // The map's own transform (render.ts, drawFrame).
  ctx.setTransform(
    scale,
    0,
    0,
    scale,
    dpr * (viewport.width / 2 - camera.x * camera.zoom),
    dpr * (viewport.height / 2 - camera.y * camera.zoom),
  );
  ctx.fillStyle = breath.ground;
  for (const [phase, path] of breath.phases.entries()) {
    if (!path) continue;
    if (breath.overlapping) {
      // Each phase takes the place of what lies under it, so two veils never add up to
      // more than AMPLITUDE.
      ctx.globalCompositeOperation = 'destination-out';
      ctx.globalAlpha = 1;
      ctx.fill(path);
      ctx.globalCompositeOperation = 'source-over';
    }
    ctx.globalAlpha = veil(phase, elapsed);
    ctx.fill(path);
  }
  ctx.globalAlpha = 1;
}
