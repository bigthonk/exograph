// Where the map is, read from its engine through what the engine already shows, so that
// the engine needs no change for this layer.

import type { Camera, Viewport } from '../camera';
import type { AtlasEngine } from '../engine';

export interface AmbientView {
  camera: Camera;
  viewport: Viewport;
  /** Something is under the pointer, and the map shows it so. */
  hovered: boolean;
}

/** The view of a mounted map; null while it has no size, or no engine. */
export function engineView(
  engine: Pick<AtlasEngine, 'zoom' | 'project'> | null,
  canvas: HTMLCanvasElement | null,
): AmbientView | null {
  if (!engine || !canvas) return null;
  // The engine writes the size it draws at on its canvas (engine.ts, resize).
  const width = Number.parseFloat(canvas.style.width);
  const height = Number.parseFloat(canvas.style.height);
  if (!(width > 0 && height > 0)) return null;
  const { zoom } = engine;
  const origin = engine.project({ x: 0, y: 0 });
  return {
    camera: {
      x: (width / 2 - origin.x) / zoom,
      y: (height / 2 - origin.y) / zoom,
      zoom,
    },
    viewport: { width, height },
    // The engine's only outward sign of what it has under the pointer (engine.ts, onMove).
    // It leaves the cursor as it was when the pointer leaves the map.
    hovered: canvas.style.cursor === 'pointer' && canvas.matches(':hover'),
  };
}
