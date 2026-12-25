// The picture of one moment on a canvas: the recap player's own painter, in the page's ink,
// with the links that nothing dates dashed over it.

import { worldToScreen, type Camera, type Viewport } from '../../atlas/camera';
import type { Bounds } from '../../atlas/layout';
import { drawFrame, type Ink } from '../../recap/player/draw';
import type { Picture } from './stage';

const MARGIN = 40;
/** The dashes stop short of a note's disc. */
const CLEAR = 8;

/** All that the timelapse will draw, in view. One note alone sits in the middle. */
export function overviewOf(bounds: Bounds, { width, height }: Viewport): Camera {
  const fit = (size: number, room: number) =>
    size > 0 ? Math.max(1, room - MARGIN * 2) / size : Number.POSITIVE_INFINITY;
  const zoom = Math.min(
    fit(bounds.maxX - bounds.minX, width),
    fit(bounds.maxY - bounds.minY, height),
  );
  return {
    x: (bounds.minX + bounds.maxX) / 2,
    y: (bounds.minY + bounds.maxY) / 2,
    zoom: Number.isFinite(zoom) ? zoom : 1,
  };
}

export function paint(
  ctx: CanvasRenderingContext2D,
  picture: Picture,
  camera: Camera,
  viewport: Viewport,
  dpr: number,
  ink: Ink,
) {
  drawFrame(ctx, picture.frame, camera, viewport, dpr, ink);
  // Links with no date, dashed, so that they do not pass for ones that were there by then.
  ctx.strokeStyle = ink.ink;
  ctx.globalAlpha = 0.35;
  ctx.lineWidth = 1;
  ctx.setLineDash([2, 5]);
  ctx.beginPath();
  for (const { from, to } of picture.undated) {
    const a = worldToScreen(camera, viewport, from.x, from.y);
    const b = worldToScreen(camera, viewport, to.x, to.y);
    const length = Math.hypot(b.x - a.x, b.y - a.y);
    if (length <= CLEAR * 2) continue;
    const [dx, dy] = [((b.x - a.x) / length) * CLEAR, ((b.y - a.y) / length) * CLEAR];
    ctx.moveTo(a.x + dx, a.y + dy);
    ctx.lineTo(b.x - dx, b.y - dy);
  }
  ctx.stroke();
  ctx.setLineDash([]);
  ctx.globalAlpha = 1;
}
