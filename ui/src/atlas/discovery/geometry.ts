// The drawing in screen pixels. Pure, so the shapes are tested without a canvas.

import { worldToScreen, type Camera, type Viewport } from '../camera';
import type { WorldPoint } from './types';

export interface ScreenPoint {
  x: number;
  y: number;
  r: number;
}

/** A place is never drawn smaller than this, however far out the map is. */
const MIN_RADIUS = 5;

export function toScreen(point: WorldPoint, camera: Camera, viewport: Viewport): ScreenPoint {
  const { x, y } = worldToScreen(camera, viewport, point.x, point.y);
  return { x, y, r: Math.max(MIN_RADIUS, point.r * camera.zoom) };
}

export interface Curve {
  d: string;
  mid: { x: number; y: number };
  /** Where the line arrives at each end, and the direction it comes from, in radians. */
  start: { x: number; y: number; angle: number };
  end: { x: number; y: number; angle: number };
}

/** The gap between a place and the line that ends at it. */
const CLEAR = 4;

/**
 * The line of a step, bent as the atlas bends its edges. Two places drawn at one point,
 * such as two files of a repository, are joined by a loop, so the step is still seen.
 */
export function curveBetween(a: ScreenPoint, b: ScreenPoint): Curve {
  const dx = b.x - a.x;
  const dy = b.y - a.y;
  const length = Math.hypot(dx, dy);
  if (length < a.r + b.r + 3 * CLEAR) {
    const r = Math.max(a.r, b.r) + CLEAR;
    const [left, right, top] = [a.x - r, a.x + r, a.y - r * 3.5];
    return {
      d: `M${left} ${a.y} C${left} ${top} ${right} ${top} ${right} ${a.y}`,
      mid: { x: a.x, y: a.y - r * 2.625 },
      start: { x: left, y: a.y, angle: Math.PI / 2 },
      end: { x: right, y: a.y, angle: Math.PI / 2 },
    };
  }
  const cx = (a.x + b.x) / 2 - dy * 0.12;
  const cy = (a.y + b.y) / 2 + dx * 0.12;
  // From each place towards the control point, so that the line starts at its rim.
  const leave = (p: ScreenPoint) => {
    const angle = Math.atan2(cy - p.y, cx - p.x);
    const from = p.r + CLEAR;
    return {
      x: p.x + Math.cos(angle) * from,
      y: p.y + Math.sin(angle) * from,
      angle: angle + Math.PI,
    };
  };
  const start = leave(a);
  const end = leave(b);
  return {
    d: `M${start.x} ${start.y} Q${cx} ${cy} ${end.x} ${end.y}`,
    mid: { x: (start.x + 2 * cx + end.x) / 4, y: (start.y + 2 * cy + end.y) / 4 },
    start,
    end,
  };
}

/** An arrowhead with its tip at `at`. */
export function arrowhead({ x, y, angle }: Curve['end']): string {
  const corner = (turn: number) =>
    `${x - Math.cos(angle + turn) * 11} ${y - Math.sin(angle + turn) * 11}`;
  return `M${x} ${y} L${corner(0.42)} L${corner(-0.42)} Z`;
}

/** A name's height and the most width it may take, as JourneyMap.tsx draws it. */
export const NAME = { width: 176, height: 24 };
/** The radius of the mark in the middle of a step that is not established. */
export const BADGE = 11;

export interface NamePlace {
  /** The middle of the name's top edge. */
  x: number;
  y: number;
}

interface Box {
  left: number;
  right: number;
  top: number;
  bottom: number;
}

const meets = (a: Box, b: Box) =>
  a.left < b.right && b.left < a.right && a.top < b.bottom && b.top < a.bottom;

/**
 * Where each name goes: under its place, or over or beside it where another name or a mark
 * is in the way. Null leaves out a name with no room, unless it is `needed`.
 */
export function placeNames(
  names: ReadonlyArray<{ title: string; point: ScreenPoint; needed: boolean }>,
  marks: readonly ScreenPoint[],
  viewport: Viewport,
): Array<NamePlace | null> {
  const taken: Box[] = marks.map(({ x, y, r }) => ({
    left: x - r,
    right: x + r,
    top: y - r,
    bottom: y + r,
  }));
  return names.map(({ title, point, needed }) => {
    // A guess on the wide side: the text is not measured.
    const half = Math.min(NAME.width, title.length * 7.5 + 18) / 2;
    const inside = (x: number) =>
      Math.min(Math.max(x, half), Math.max(half, viewport.width - half));
    const away = point.r + 8;
    const beside = point.y - NAME.height / 2;
    const under = { x: inside(point.x), y: point.y + away };
    const box = ({ x, y }: NamePlace): Box => ({
      left: x - half,
      right: x + half,
      top: y,
      bottom: y + NAME.height,
    });
    const free = [
      under,
      { x: under.x, y: point.y - away - NAME.height },
      { x: inside(point.x - away - half), y: beside },
      { x: inside(point.x + away + half), y: beside },
    ].find(
      (spot) =>
        spot.y >= 0 &&
        spot.y + NAME.height <= viewport.height &&
        !taken.some((other) => meets(box(spot), other)),
    );
    const lowest = Math.max(0, viewport.height - NAME.height);
    const spot = free ?? (needed ? { x: under.x, y: Math.min(under.y, lowest) } : null);
    if (spot) taken.push(box(spot));
    return spot;
  });
}
