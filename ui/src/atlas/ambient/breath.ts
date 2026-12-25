// How the idle map breathes: each note's ink lightens a little and darkens again, slowly,
// out of step with its neighbours. Nothing travels, grows or rings, as a live call does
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
 * The most of the ground's colour ever laid over a note: #222 becomes #535353 on white,
 * which still has a contrast of more than 7 to 1.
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
}

export function makeBreath(marks: readonly Mark[], view: Omit<Breath, 'phases'>): Breath {
  const phases = Array.from<Path2D | null>({ length: PHASES }).fill(null);
  for (const { key, x, y, r } of marks) {
    const path = (phases[hashString(key) % PHASES] ??= new Path2D());
    path.moveTo(x + r, y);
    path.arc(x, y, r, 0, Math.PI * 2);
  }
  return { ...view, phases };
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
    ctx.globalAlpha = veil(phase, elapsed);
    ctx.fill(path);
  }
  ctx.globalAlpha = 1;
}
