// The atlas camera (design spec 8.1): the world point at the centre of the view and the
// zoom, kept between 0.15 and 4. Pure functions, so pan, zoom and fit are tested alone.

import type { Bounds } from './layout';

export interface Camera {
  /** The world point at the centre of the viewport. */
  x: number;
  y: number;
  zoom: number;
}

export interface Viewport {
  width: number;
  height: number;
}

export const MIN_ZOOM = 0.15;
export const MAX_ZOOM = 4;
/** One press of `+` or `-`, or of Zoom in or Zoom out. */
export const ZOOM_STEP = 1.25;
/** One press of Shift+arrow, or of a Pan button, in CSS pixels. */
export const PAN_STEP = 96;
/** Sea around the islands when fitting (spec 8.1). */
export const FIT_MARGIN = 32;

export function clampZoom(zoom: number): number {
  return Math.min(MAX_ZOOM, Math.max(MIN_ZOOM, zoom));
}

export function worldToScreen(camera: Camera, viewport: Viewport, x: number, y: number) {
  return {
    x: (x - camera.x) * camera.zoom + viewport.width / 2,
    y: (y - camera.y) * camera.zoom + viewport.height / 2,
  };
}

export function screenToWorld(camera: Camera, viewport: Viewport, x: number, y: number) {
  return {
    x: (x - viewport.width / 2) / camera.zoom + camera.x,
    y: (y - viewport.height / 2) / camera.zoom + camera.y,
  };
}

/** Zooms by `factor`, keeping the world point under the screen point `at` where it is. */
export function zoomAt(
  camera: Camera,
  viewport: Viewport,
  factor: number,
  at: { x: number; y: number } = { x: viewport.width / 2, y: viewport.height / 2 },
): Camera {
  const zoom = clampZoom(camera.zoom * factor);
  const before = screenToWorld(camera, viewport, at.x, at.y);
  // Solve for the camera centre that puts `before` back under `at` at the new zoom.
  return {
    zoom,
    x: before.x - (at.x - viewport.width / 2) / zoom,
    y: before.y - (at.y - viewport.height / 2) / zoom,
  };
}

/** Moves the view by a distance in screen pixels: content follows the hand. */
export function panBy(camera: Camera, dx: number, dy: number): Camera {
  return { ...camera, x: camera.x - dx / camera.zoom, y: camera.y - dy / camera.zoom };
}

/** The camera that frames `bounds` with `margin` pixels of sea on every side. */
export function fitBounds(
  bounds: Bounds,
  viewport: Viewport,
  margin = FIT_MARGIN,
  maxZoom = MAX_ZOOM,
): Camera {
  const width = Math.max(1, bounds.maxX - bounds.minX);
  const height = Math.max(1, bounds.maxY - bounds.minY);
  const zoom = clampZoom(
    Math.min(
      maxZoom,
      Math.max(1, viewport.width - margin * 2) / width,
      Math.max(1, viewport.height - margin * 2) / height,
    ),
  );
  return { x: (bounds.minX + bounds.maxX) / 2, y: (bounds.minY + bounds.maxY) / 2, zoom };
}

/** The world rectangle the viewport shows. */
export function visibleBounds(camera: Camera, viewport: Viewport): Bounds {
  const halfW = viewport.width / 2 / camera.zoom;
  const halfH = viewport.height / 2 / camera.zoom;
  return {
    minX: camera.x - halfW,
    minY: camera.y - halfH,
    maxX: camera.x + halfW,
    maxY: camera.y + halfH,
  };
}

/** Whether a world point lies inside the viewport, less `inset` pixels on each side. */
export function isOnScreen(
  camera: Camera,
  viewport: Viewport,
  x: number,
  y: number,
  inset = 0,
): boolean {
  const p = worldToScreen(camera, viewport, x, y);
  return (
    p.x >= inset && p.y >= inset && p.x <= viewport.width - inset && p.y <= viewport.height - inset
  );
}

/** The spec's camera easing, `--ease-in-out`: cubic-bezier(0.4, 0, 0.2, 1). */
export function easeInOut(t: number): number {
  if (t <= 0) return 0;
  if (t >= 1) return 1;
  // Solve the bezier's x for t by Newton's method, then read y.
  const x1 = 0.4;
  const x2 = 0.2;
  const y1 = 0;
  const y2 = 1;
  const bez = (u: number, a: number, b: number) =>
    3 * a * u * (1 - u) ** 2 + 3 * b * u ** 2 * (1 - u) + u ** 3;
  const dBez = (u: number, a: number, b: number) =>
    3 * a * (1 - u) ** 2 + 6 * (b - a) * u * (1 - u) + 3 * (1 - b) * u ** 2;
  let u = t;
  for (let i = 0; i < 6; i++) {
    const dx = bez(u, x1, x2) - t;
    const d = dBez(u, x1, x2);
    if (Math.abs(dx) < 1e-5 || d === 0) break;
    u -= dx / d;
  }
  return bez(Math.min(1, Math.max(0, u)), y1, y2);
}

/** The camera a fraction `t` of the way from `a` to `b`, zooming geometrically. */
export function interpolate(a: Camera, b: Camera, t: number): Camera {
  const k = easeInOut(t);
  return {
    x: a.x + (b.x - a.x) * k,
    y: a.y + (b.y - a.y) * k,
    zoom: a.zoom * (b.zoom / a.zoom) ** k,
  };
}
