// Where a history's notes sit. The places come once, from the listing at the start of the
// load, by the Atlas's own layout: a frame only says which of them are drawn, so nothing
// moves as notes come and go, and a whole vault looks as it does on the map.

import { layoutVault, noteKey, type WorldLayout } from '../../atlas/layout';
import { buildWorld, topFolder } from '../../atlas/model';
import type { GraphFolder } from '../../atlas/types';
import type { Listing, Part } from './listing';

export function placesOf(
  listed: ReadonlyArray<{ part: Part; now: Listing }>,
  given: WorldLayout | undefined,
): Map<string, { x: number; y: number }> {
  const world =
    given ??
    buildWorld(
      listed.map(({ part, now }) => ({ id: part.vault, notes: now.total })),
      [],
    );
  const places = new Map<string, { x: number; y: number }>();
  for (const { part, now } of listed) {
    const island = world.byId.get(part.vault);
    // A vault that the given map does not have gets no places.
    if (!island) continue;
    const folders = new Map<string, GraphFolder>();
    for (const note of now.notes) {
      const path = topFolder(note.path);
      const folder = folders.get(path) ?? { path, notes: [] };
      folder.notes.push(note);
      folders.set(path, folder);
    }
    for (const { note, x, y } of layoutVault(island, [...folders.values()], [], world.groups)
      .notes) {
      places.set(noteKey(note.vault, note.path), { x, y });
    }
  }
  return places;
}
