// The prototype's scene: what the production renderer draws (../../model.ts Scene),
// built with the stable layout, and from vaults whose listing is still coming in. The
// production canvas, frame planner and painter take it as it is.
//
// The edge rules repeat buildScene's (both ends readable and placed, spec 8.1); a test
// holds the two to the same edges. A production change would give buildScene the layout
// to use instead of repeating them.

import {
  noteKey,
  type PlacedNote,
  type ShelfCell,
  type VaultLayout,
  type WorldLayout,
} from '../../layout';
import type { LoadedVault, Scene, SceneEdge } from '../../model';
import { stableVault, type FolderCount, type Seats } from './stable-layout';

export interface StableLoaded extends LoadedVault {
  /** Every top folder of the vault with its count; null before the first page. */
  folderIndex: readonly FolderCount[] | null;
}

/**
 * The seats each loaded vault's notes took the last time a scene was built. A page keeps
 * one for as long as it is open, so that notes stay where they were drawn.
 */
export type SeatMemory = Map<string, Seats>;

/** As model.ts, so the production hit test reads this scene's grid. */
const CELL = 96;

/**
 * Places the vaults' notes on `world` (from stableWorld) and resolves every edge. With
 * `memory`, notes it seated before keep their seats, and the seats given now replace
 * what it held: a vault that is no longer loaded is forgotten, and laid out afresh when
 * it is listed again. Building twice from the same input changes nothing.
 */
export function buildStableScene(
  world: WorldLayout,
  loaded: readonly StableLoaded[],
  memory?: SeatMemory,
): Scene {
  const vaults = new Map<string, VaultLayout>();
  const notes = new Map<string, PlacedNote>();
  const shelfByKey = new Map<string, ShelfCell>();
  const seated: SeatMemory = new Map();
  for (const vault of loaded) {
    const island = world.byId.get(vault.id);
    if (!island) continue;
    const layout = stableVault(
      island,
      vault.folderIndex,
      vault.folders,
      vault.sources,
      memory?.get(vault.id),
    );
    seated.set(vault.id, layout.seats);
    vaults.set(vault.id, layout);
    for (const note of layout.notes) notes.set(note.key, note);
    for (const cell of layout.shelf) shelfByKey.set(noteKey(cell.vault, cell.path), cell);
  }
  if (memory) {
    memory.clear();
    for (const [id, seats] of seated) memory.set(id, seats);
  }
  const edges: SceneEdge[] = [];
  const edgesByNote = new Map<string, SceneEdge[]>();
  const add = (key: string, edge: SceneEdge) => {
    const list = edgesByNote.get(key);
    if (list) list.push(edge);
    else edgesByNote.set(key, [edge]);
  };
  for (const vault of loaded) {
    if (!vaults.has(vault.id)) continue;
    for (const edge of vault.edges) {
      const from = notes.get(noteKey(edge.from.vault, edge.from.note));
      if (!from) continue;
      const scene: SceneEdge = { kind: edge.kind, from };
      if (edge.name !== undefined) scene.name = edge.name;
      if (edge.kind === 'anchor') {
        const reef = edge.to.repo === undefined ? undefined : world.reefByRepo.get(edge.to.repo);
        if (!reef) continue;
        scene.toReef = reef;
      } else {
        const vaultId = edge.to.vault ?? edge.from.vault;
        if (edge.to.note === undefined || !world.byId.has(vaultId)) continue;
        const key = noteKey(vaultId, edge.to.note);
        const toNote = notes.get(key);
        const toShelf = shelfByKey.get(key);
        if (toNote) scene.toNote = toNote;
        else if (toShelf) scene.toShelf = toShelf;
        else continue;
      }
      edges.push(scene);
      add(from.key, scene);
      if (scene.toNote) add(scene.toNote.key, scene);
    }
  }
  const grid = new Map<string, PlacedNote[]>();
  for (const note of notes.values()) {
    const key = `${String(Math.floor(note.x / CELL))},${String(Math.floor(note.y / CELL))}`;
    const list = grid.get(key);
    if (list) list.push(note);
    else grid.set(key, [note]);
  }
  return { world, vaults, notes, edges, edgesByNote, grid };
}
