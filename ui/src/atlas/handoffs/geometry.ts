import type { Viewport } from '../camera';
import type { ProjectedNote } from './types';

type Point = ProjectedNote['point'];

export function visible({ x, y }: Point, { width, height }: Viewport) {
  return x >= 0 && x < width && y >= 0 && y < height;
}

// Reverse of render.ts arc(destination, source). The moving tip and the partial
// quadratic share a control point construction, so there is no second route.
export function trace(a: Point, b: Point, t: number) {
  const dx = b.x - a.x;
  const dy = b.y - a.y;
  const cx = t * (dx / 2 + 0.12 * dy);
  const cy = t * (dy / 2 - 0.12 * dx);
  const x = a.x + 2 * (1 - t) * cx + t * t * dx;
  const y = a.y + 2 * (1 - t) * cy + t * t * dy;
  return { x, y, d: `M${a.x} ${a.y} Q${a.x + cx} ${a.y + cy} ${x} ${y}` };
}
