// Draws a frame, and the pulses over it, on a 2D canvas: dots, thin links and two colours
// from the token sheet, so it follows the theme.

import { worldToScreen, type Camera, type Viewport } from '../camera';
import type { Bounds } from '../layout';
import type { DisplayActivity, DisplayFrame, DisplayNode } from './types';

/** The most a frame may cost to draw. The Atlas holds as many notes (DESIGN, section 12). */
export const MAX_NODES = 2000;
export const MAX_LINKS = 8000;
/** How far into a frame to look for them. */
const NODES_READ = MAX_NODES * 5;
const LINKS_READ = MAX_LINKS * 5;
/** A canvas never holds more pixels than a 4K screen has. */
export const MAX_PIXELS = 3840 * 2160;
/** A few notes are not blown up to fill the screen. */
const MAX_ZOOM = 2;

type Dot = Pick<DisplayNode, 'x' | 'y' | 'r'>;

/** A frame checked and cut to what is drawn. */
export interface Picture {
  dots: ReadonlyMap<string, Dot>;
  /** By the ids of their ends in either order. The ends keep the frame's own order. */
  links: ReadonlyMap<string, readonly [Dot, Dot]>;
  bounds: Bounds;
  /** How many notes the frame had, drawn or not. */
  total: number;
}

const pair = (a: string, b: string) => JSON.stringify(a < b ? [a, b] : [b, a]);

/** The link between two notes, whichever way it is told. */
export function linkOf(picture: Picture, a: string, b: string) {
  return picture.links.get(pair(a, b));
}

export function compose(frame: DisplayFrame): Picture {
  const dots = new Map<string, Dot>();
  const bounds = { minX: Infinity, minY: Infinity, maxX: -Infinity, maxY: -Infinity };
  for (const { id, x, y, r } of frame.nodes.slice(0, NODES_READ)) {
    if (dots.size >= MAX_NODES) break;
    if (!Number.isFinite(x) || !Number.isFinite(y) || !(r > 0 && r < Infinity)) continue;
    dots.set(id, { x, y, r });
    bounds.minX = Math.min(bounds.minX, x - r);
    bounds.minY = Math.min(bounds.minY, y - r);
    bounds.maxX = Math.max(bounds.maxX, x + r);
    bounds.maxY = Math.max(bounds.maxY, y + r);
  }
  const links = new Map<string, readonly [Dot, Dot]>();
  for (const { from, to } of frame.links.slice(0, LINKS_READ)) {
    if (links.size >= MAX_LINKS) break;
    const a = dots.get(from);
    const b = dots.get(to);
    if (!a || !b || a === b) continue;
    const key = pair(from, to);
    if (!links.has(key)) links.set(key, [a, b]);
  }
  return {
    dots,
    links,
    bounds: dots.size > 0 ? bounds : { minX: 0, minY: 0, maxX: 0, maxY: 0 },
    total: frame.nodes.length,
  };
}

/** The camera that shows the whole picture with room around it. */
export function fit({ bounds }: Picture, view: Viewport): Camera {
  const margin = Math.min(view.width, view.height) * 0.12;
  return {
    x: (bounds.minX + bounds.maxX) / 2,
    y: (bounds.minY + bounds.maxY) / 2,
    zoom: Math.min(
      MAX_ZOOM,
      (view.width - margin * 2) / Math.max(1, bounds.maxX - bounds.minX),
      (view.height - margin * 2) / Math.max(1, bounds.maxY - bounds.minY),
    ),
  };
}

/** Device pixels to a CSS pixel, held under the canvas's limit. */
export function pixelScale(view: Viewport, wanted = window.devicePixelRatio || 1): number {
  return Math.min(wanted, Math.sqrt(MAX_PIXELS / Math.max(1, view.width * view.height)));
}

export interface Ink {
  ground: string;
  ink: string;
}

export function readInk(): Ink {
  const style = getComputedStyle(document.documentElement);
  return {
    ground: style.getPropertyValue('--bg').trim() || 'Canvas',
    ink: style.getPropertyValue('--fg').trim() || 'CanvasText',
  };
}

interface Point {
  x: number;
  y: number;
}

/** The Atlas's gentle arc: where it bends. */
function bend(a: Point, b: Point): Point {
  return { x: (a.x + b.x) / 2 - (b.y - a.y) * 0.12, y: (a.y + b.y) / 2 + (b.x - a.x) * 0.12 };
}

/** Fills the canvas with the ground, and the picture if there is one. */
export function paintPicture(
  ctx: CanvasRenderingContext2D,
  picture: Picture | null,
  view: Viewport,
  scale: number,
  { ground, ink }: Ink,
) {
  ctx.setTransform(scale, 0, 0, scale, 0, 0);
  ctx.globalAlpha = 1;
  // Cleared as well as filled: over a ground that lets light through, the last picture would
  // still be there.
  ctx.clearRect(0, 0, view.width, view.height);
  ctx.fillStyle = ground;
  ctx.fillRect(0, 0, view.width, view.height);
  if (!picture) return;
  const camera = fit(picture, view);
  const at = (p: Point) => worldToScreen(camera, view, p.x, p.y);
  ctx.beginPath();
  for (const [from, to] of picture.links.values()) {
    const a = at(from);
    const b = at(to);
    const c = bend(a, b);
    ctx.moveTo(a.x, a.y);
    ctx.quadraticCurveTo(c.x, c.y, b.x, b.y);
  }
  ctx.strokeStyle = ink;
  ctx.lineWidth = 1;
  ctx.globalAlpha = 0.26;
  ctx.stroke();
  ctx.beginPath();
  for (const dot of picture.dots.values()) {
    const p = at(dot);
    const r = Math.max(1.2, dot.r * camera.zoom);
    ctx.moveTo(p.x + r, p.y);
    ctx.arc(p.x, p.y, r, 0, Math.PI * 2);
  }
  ctx.fillStyle = ink;
  ctx.globalAlpha = 0.9;
  ctx.fill();
  ctx.globalAlpha = 1;
}

/** One note a call touched, and the note it came from when it ran along a link. */
export interface Run {
  to: string;
  from?: string;
}

/** A call being shown, from 0 to 1 of its time; or null for a still outline. */
export interface Pulse {
  kind: DisplayActivity['kind'];
  runs: readonly Run[];
  progress: number | null;
}

/** Clears the upper canvas and draws the pulses on it. */
export function paintPulses(
  ctx: CanvasRenderingContext2D,
  picture: Picture | null,
  pulses: readonly Pulse[],
  view: Viewport,
  scale: number,
  { ink }: Ink,
) {
  ctx.setTransform(scale, 0, 0, scale, 0, 0);
  ctx.clearRect(0, 0, view.width, view.height);
  if (!picture) return;
  const camera = fit(picture, view);
  ctx.strokeStyle = ink;
  for (const { kind, runs, progress } of pulses) {
    for (const { to, from } of runs) {
      const dot = picture.dots.get(to);
      if (!dot) continue;
      const p = worldToScreen(camera, view, dot.x, dot.y);
      const r = Math.max(1.2, dot.r * camera.zoom);
      const link = from === undefined ? undefined : linkOf(picture, from, to);
      if (link) {
        const [a, b] = link.map((end) => worldToScreen(camera, view, end.x, end.y)) as [
          Point,
          Point,
        ];
        const start = link[1] === dot ? a : b;
        const reach = progress === null ? 1 : Math.min(1, progress * 2);
        // The link's own arc whichever way it is run, cut at `reach` (de Casteljau).
        const c = bend(a, b);
        const mix = (v: Point, w: Point) => ({
          x: v.x + (w.x - v.x) * reach,
          y: v.y + (w.y - v.y) * reach,
        });
        const c1 = mix(start, c);
        const head = mix(c1, mix(c, p));
        ctx.globalAlpha = progress === null ? 0.8 : 0.8 * (1 - progress);
        ctx.lineWidth = 1.5;
        ctx.beginPath();
        ctx.moveTo(start.x, start.y);
        ctx.quadraticCurveTo(c1.x, c1.y, head.x, head.y);
        ctx.stroke();
      }
      const t = progress === null ? 0.25 : link ? Math.max(0, progress * 2 - 1) : progress;
      if (t === 0) continue;
      ctx.globalAlpha = progress === null ? 0.9 : 0.8 * (1 - t);
      ctx.lineWidth = kind === 'write' ? 2.5 : 1.5;
      ctx.beginPath();
      ctx.arc(p.x, p.y, r + 3 + 14 * t, 0, Math.PI * 2);
      ctx.stroke();
    }
  }
  ctx.globalAlpha = 1;
}
