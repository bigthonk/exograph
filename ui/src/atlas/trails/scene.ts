// The two things the overlay asks of the map, answered from what the atlas has loaded:
// where a place is, and whether two places are linked. No call to the server.

import type { FiringPlace } from '../firing';
import { noteKey } from '../layout';
import { edgeEnd } from '../lod';
import { edgeValidOn, passes, type Filters, type Scene, type SceneEdge } from '../model';
import { placeKey, type Linked, type Project, type Projection } from './types';

export interface MapCamera {
  /** A point of the map in CSS pixels of the canvas. AtlasEngine has both. */
  project: (point: { x: number; y: number }) => { x: number; y: number };
  readonly zoom: number;
}

const MISSING: Projection = { state: 'missing' };
const REFUSED: Projection = { state: 'refused' };

/**
 * Projects places with the camera as it is at each call. A note that is not drawn is
 * `missing`: it is never given its vault's place, which would show where it belongs.
 * A vault the overview does not list is one the viewer may not read: `refused`.
 */
export function sceneProject(
  scene: Scene,
  camera: MapCamera,
  filters: Filters,
  focusedVault: string | null,
): Project {
  const sources = new Map(
    [...scene.vaults.values()].flatMap((vault) =>
      vault.shelf.map((cell) => [noteKey(cell.vault, cell.path), cell] as const),
    ),
  );
  const shown = (x: number, y: number, r: number): Projection => ({
    state: 'shown',
    ...camera.project({ x, y }),
    r: r * camera.zoom,
  });
  return (place) => {
    const { world } = scene;
    if (place.repo !== undefined) {
      const reef = world.reefByRepo.get(place.repo);
      return reef ? shown(reef.x, reef.y, reef.r) : MISSING;
    }
    // Before the overview is in, no vault is known to be out of reach.
    if (place.vault === undefined || world.islands.length === 0) return MISSING;
    const island = world.byId.get(place.vault);
    if (!island) return REFUSED;
    if (filters.hiddenVaults.has(place.vault)) return MISSING;
    if (place.note === undefined) return shown(island.cx, island.cy, 24);
    const key = noteKey(place.vault, place.note);
    const note = scene.notes.get(key);
    if (note) return passes(filters, note, focusedVault) ? shown(note.x, note.y, note.r) : MISSING;
    const cell = sources.get(key);
    return cell ? shown(cell.x + cell.w / 2, cell.y, 4) : MISSING;
  };
}

/** The place an edge of the map leads to. */
export function endOf(edge: SceneEdge): FiringPlace | null {
  if (edge.toNote) return { vault: edge.toNote.note.vault, note: edge.toNote.note.path };
  if (edge.toShelf) return { vault: edge.toShelf.vault, note: edge.toShelf.path };
  return edge.toReef ? { repo: edge.toReef.repo } : null;
}

/** Whether the map draws an edge between two places on `asOf` (null for now). */
export function linkedBy(edges: readonly SceneEdge[], asOf: string | null): Linked {
  const pair = (a: FiringPlace, b: FiringPlace) => JSON.stringify([placeKey(a), placeKey(b)]);
  const known = new Set<string>();
  for (const edge of edges) {
    const to = endOf(edge);
    if (!to || !edgeEnd(edge) || !edgeValidOn(edge, asOf)) continue;
    const from = { vault: edge.from.note.vault, note: edge.from.note.path };
    known.add(pair(from, to));
    known.add(pair(to, from));
  }
  return (a, b) => known.has(pair(a, b));
}
