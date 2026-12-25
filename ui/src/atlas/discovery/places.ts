import type { Scene } from '../model';
import { isCode, placeKey } from './route';
import type { JourneyMapInput, WorldPoint } from './types';

/** Where a scene of the Atlas draws notes, sources and repositories. */
export function mapOf(scene: Scene): JourneyMapInput {
  const shelf = new Map<string, WorldPoint>();
  for (const { shelf: cells } of scene.vaults.values()) {
    for (const cell of cells) {
      const { vault, path: note, title, x, y, w, h } = cell;
      shelf.set(placeKey({ vault, note, title }), {
        x: x + w / 2,
        y: y + h / 2,
        r: Math.min(w, h) / 2,
      });
    }
  }
  return {
    bounds: scene.world.bounds,
    locate: (place) => {
      if (isCode(place)) return scene.world.reefByRepo.get(place.repo) ?? null;
      const key = placeKey(place);
      return scene.notes.get(key) ?? shelf.get(key) ?? null;
    },
  };
}
