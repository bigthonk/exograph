// Paints a frame in one ink on one paper, both tokens of the page, so it follows the
// theme. The camera is the overview of the whole recap: it never moves while one plays.

import { worldToScreen, type Camera, type Viewport } from '../../atlas/camera';
import { drawnCurve, type RecapFrame, type Tone } from './frame';
import type { Point, RecapPlan } from './plan';

export interface Ink {
  ink: string;
  paper: string;
}

const MARGIN = 40;
const TONES: readonly Tone[] = ['before', 'changed', 'now'];
const EDGE = { before: [0.18, 1], changed: [0.5, 1], now: [1, 1.5] } as const;
const NOTE = { before: [0.4, 2], changed: [0.8, 3], now: [1, 4] } as const;

export function readInk(element: Element): Ink {
  const style = getComputedStyle(element);
  const token = (name: string, or: string) => style.getPropertyValue(name).trim() || or;
  return { ink: token('--fg', 'black'), paper: token('--surface', 'white') };
}

/** Everything the recap will ever draw, in view. Any coordinates do, so no zoom limits. */
export function overview({ bounds }: RecapPlan, viewport: Viewport): Camera {
  const fit = (size: number, room: number) =>
    size > 0 ? Math.max(1, room - MARGIN * 2) / size : Number.POSITIVE_INFINITY;
  const zoom = Math.min(
    fit(bounds.maxX - bounds.minX, viewport.width),
    fit(bounds.maxY - bounds.minY, viewport.height),
  );
  return {
    x: (bounds.minX + bounds.maxX) / 2,
    y: (bounds.minY + bounds.maxY) / 2,
    zoom: Number.isFinite(zoom) ? zoom : 1,
  };
}

export function drawFrame(
  ctx: CanvasRenderingContext2D,
  frame: RecapFrame,
  camera: Camera,
  viewport: Viewport,
  dpr: number,
  { ink, paper }: Ink,
) {
  const at = (p: Point) => worldToScreen(camera, viewport, p.x, p.y);
  const disc = (p: Point, radius: number) => {
    ctx.moveTo(p.x + radius, p.y);
    ctx.arc(p.x, p.y, radius, 0, Math.PI * 2);
  };
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.globalAlpha = 1;
  ctx.fillStyle = paper;
  // One more, for the part of a pixel that a fractional ratio rounds up to.
  ctx.fillRect(0, 0, viewport.width + 1, viewport.height + 1);
  ctx.strokeStyle = ink;

  // One path for each tone, so a thousand changes are a handful of strokes and fills.
  const heads: Point[] = [];
  for (const tone of TONES) {
    [ctx.globalAlpha, ctx.lineWidth] = EDGE[tone];
    ctx.beginPath();
    for (const edge of frame.edges) {
      if (edge.tone !== tone) continue;
      const start = at(edge.from);
      const curve = drawnCurve(edge);
      const control = at(curve.control);
      const head = at(curve.head);
      ctx.moveTo(start.x, start.y);
      ctx.quadraticCurveTo(control.x, control.y, head.x, head.y);
      if (edge.drawn < 1 && tone === 'now') heads.push(head);
    }
    ctx.stroke();
  }

  for (const tone of TONES) {
    const [alpha, base] = NOTE[tone];
    const notes = frame.notes.filter((note) => note.tone === tone);
    const radius = (note: (typeof notes)[number]) =>
      (base + Math.min(3, note.lines * 0.5)) * note.grown;
    // Paper first, so that no link shows through a note.
    for (const [style, opacity, more] of [
      [paper, 1, 1],
      [ink, alpha, 0],
    ] as const) {
      ctx.fillStyle = style;
      ctx.globalAlpha = opacity;
      ctx.beginPath();
      for (const note of notes) disc(at(note), radius(note) + more);
      ctx.fill();
    }
  }

  for (const [style, radius] of [
    [paper, 4],
    [ink, 2.5],
  ] as const) {
    ctx.globalAlpha = 1;
    ctx.fillStyle = style;
    ctx.beginPath();
    for (const head of heads) disc(head, radius);
    ctx.fill();
  }

  ctx.lineWidth = 1.25;
  // Fainter when many land together, so that hundreds do not hide the map.
  const strength = Math.min(1, Math.sqrt(40 / Math.max(1, frame.rings.length)));
  for (const ring of frame.rings) {
    ctx.globalAlpha = strength * (1 - ring.progress) ** 2;
    ctx.beginPath();
    disc(at(ring), 5 + 20 * (1 - (1 - ring.progress) ** 3));
    ctx.stroke();
  }
  ctx.globalAlpha = 1;
}
