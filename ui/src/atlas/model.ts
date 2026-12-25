// What the atlas shows, derived from the graph answers: the scene (every placed note,
// shelf cell, reef and edge with both ends resolved), the filters, and the
// neighbourhood. Pure, so the renderer, the tree and the tests read the same truth.

import {
  layoutVault,
  layoutWorld,
  noteKey,
  type Group,
  type Island,
  type PlacedNote,
  type Reef,
  type ShelfCell,
  type VaultLayout,
  type WorldLayout,
} from './layout';
import type { GraphEdge, GraphFolder, GraphNote } from './types';

export type ProvKey = 'stated' | 'inferred' | 'hunch' | 'none';
export type KindKey = 'human' | 'ai';

/**
 * The graph's edge kinds, and the two `links` gives for the selection: `supersedes`
 * (from the replacing note to the replaced one) and `evidence` (from a selected line's
 * note to what its author had read).
 */
export type SceneEdgeKind = GraphEdge['kind'] | 'supersedes' | 'evidence';

export interface SceneEdge {
  kind: SceneEdgeKind;
  name?: string;
  from: PlacedNote;
  /** A note at the other end, when it is a note this page has loaded. */
  toNote?: PlacedNote;
  toShelf?: ShelfCell;
  toReef?: Reef;
}

export interface LoadedVault {
  id: string;
  folders: readonly GraphFolder[];
  sources: ReadonlyArray<{ path: string; title: string }>;
  edges: readonly GraphEdge[];
}

export interface Scene {
  world: WorldLayout;
  vaults: ReadonlyMap<string, VaultLayout>;
  notes: ReadonlyMap<string, PlacedNote>;
  edges: readonly SceneEdge[];
  /** Every edge that starts or ends at a note, by note key. */
  edgesByNote: ReadonlyMap<string, readonly SceneEdge[]>;
  /** Notes by grid cell, for hit tests. */
  grid: ReadonlyMap<string, readonly PlacedNote[]>;
}

const CELL = 96;
const NO_SOURCES: LoadedVault['sources'] = [];

function cellKey(x: number, y: number): string {
  return `${Math.floor(x / CELL)},${Math.floor(y / CELL)}`;
}

/** The world layout of the overview: depends only on readable vaults, counts and reefs. */
export function buildWorld(
  vaults: ReadonlyArray<{ id: string; notes: number }>,
  reefs: readonly string[],
): WorldLayout {
  return layoutWorld(vaults, reefs);
}

/** The one vault that holds notes, when the others the caller reads hold none. */
export function onlyVault(vaults: ReadonlyArray<{ id: string; notes: number }>): string | null {
  const held = vaults.filter((v) => v.notes > 0);
  return held.length === 1 ? (held[0]?.id ?? null) : null;
}

/**
 * The vaults drawn on `day`. One whose listing is of another day keeps its notes in their
 * places until the listing of this one is in. Its sources and what its lines cite or
 * point to were true of that other day, so they wait (a relation is weighed by its notes).
 */
export function loadedOn(
  day: string | null,
  vaults: ReadonlyArray<LoadedVault & { asOf: string | null }>,
): LoadedVault[] {
  return vaults.map(({ asOf, ...vault }) =>
    asOf === day
      ? vault
      : { ...vault, sources: NO_SOURCES, edges: vault.edges.filter((e) => e.kind === 'relation') },
  );
}

/**
 * Keep the placement of each unchanged listing when another vault arrives. The store
 * replaces folders and sources rather than mutating them. A weak key lets an evicted
 * listing go, even if the island stays. Cross-vault edges are resolved afresh below.
 */
export function sceneCache() {
  const placed = new WeakMap<
    LoadedVault['folders'],
    {
      island: Island;
      sources: LoadedVault['sources'];
      groups: WorldLayout['groups'];
      layout: VaultLayout;
    }
  >();
  const place: typeof layoutVault = (island, folders, sources, groups) => {
    const last = placed.get(folders);
    if (last?.island === island && last.sources === sources && last.groups === groups) {
      return last.layout;
    }
    const layout = layoutVault(island, folders, sources, groups);
    placed.set(folders, { island, sources, groups, layout });
    return layout;
  };
  return { place, localEdges: new WeakMap<VaultLayout, WeakMap<GraphEdge, SceneEdge>>() };
}

/** Places the loaded vaults' notes on `world` and resolves every edge. */
export function buildScene(
  world: WorldLayout,
  loaded: readonly LoadedVault[],
  cache?: ReturnType<typeof sceneCache>,
): Scene {
  const place = cache?.place ?? layoutVault;
  const vaults = new Map<string, VaultLayout>();
  const notes = new Map<string, PlacedNote>();
  const shelfByKey = new Map<string, ShelfCell>();
  for (const vault of loaded) {
    const island: Island | undefined = world.byId.get(vault.id);
    // A vault the overview did not list is never drawn.
    if (!island) continue;
    const layout = place(island, vault.folders, vault.sources, world.groups);
    vaults.set(vault.id, layout);
    for (const note of layout.notes) notes.set(note.key, note);
    for (const cell of layout.shelf) shelfByKey.set(noteKey(cell.vault, cell.path), cell);
  }
  const edges: SceneEdge[] = [];
  const edgesByNote = new Map<string, SceneEdge[]>();
  const add = (key: string, edge: SceneEdge) => {
    const list = edgesByNote.get(key);
    if (list) list.push(edge);
    else edgesByNote.set(key, [edge]);
  };
  const include = (edge: SceneEdge) => {
    edges.push(edge);
    add(edge.from.key, edge);
    if (edge.toNote) add(edge.toNote.key, edge);
  };
  for (const vault of loaded) {
    const layout = vaults.get(vault.id);
    if (!layout) continue;
    let local = cache?.localEdges.get(layout);
    if (cache && !local) {
      local = new WeakMap<GraphEdge, SceneEdge>();
      cache.localEdges.set(layout, local);
    }
    for (const edge of vault.edges) {
      const known = local?.get(edge);
      if (known) {
        include(known);
        continue;
      }
      const from = notes.get(noteKey(edge.from.vault, edge.from.note));
      if (!from) continue;
      const scene: SceneEdge = { kind: edge.kind, from };
      if (edge.name !== undefined) scene.name = edge.name;
      if (edge.kind === 'anchor') {
        const reef = edge.to.repo === undefined ? undefined : world.reefByRepo.get(edge.to.repo);
        if (!reef) continue;
        scene.toReef = reef;
      } else {
        // Both ends readable (spec 8.1): an end in a vault the overview did not list is dropped.
        const vaultId = edge.to.vault ?? edge.from.vault;
        if (edge.to.note === undefined || !world.byId.has(vaultId)) continue;
        const key = noteKey(vaultId, edge.to.note);
        const toNote = notes.get(key);
        const toShelf = shelfByKey.get(key);
        if (toNote) scene.toNote = toNote;
        else if (toShelf) scene.toShelf = toShelf;
        else continue;
        // Only these two ends live and die with this one layout. Reefs and other
        // vaults can come and go independently.
        if (edge.from.vault === vault.id && vaultId === vault.id) local?.set(edge, scene);
      }
      include(scene);
    }
  }
  const grid = new Map<string, PlacedNote[]>();
  for (const note of notes.values()) {
    const key = cellKey(note.x, note.y);
    const list = grid.get(key);
    if (list) list.push(note);
    else grid.set(key, [note]);
  }
  return { world, vaults, notes, edges, edgesByNote, grid };
}

/** The repository under a world point, within `minRadius` world units even if drawn smaller. */
export function hitReef(world: WorldLayout, x: number, y: number, minRadius: number): Reef | null {
  let best: Reef | null = null;
  let bestDistance = Infinity;
  for (const reef of world.reefs) {
    const distance = Math.hypot(reef.x - x, reef.y - y);
    if (distance <= Math.max(reef.r, minRadius) && distance < bestDistance) {
      best = reef;
      bestDistance = distance;
    }
  }
  return best;
}

/** The note under a world point, within `minRadius` world units even if drawn smaller. */
export function hitNote(
  scene: Scene,
  x: number,
  y: number,
  minRadius: number,
  visible: (note: PlacedNote) => boolean = () => true,
  capRadius = false,
): PlacedNote | null {
  let best: PlacedNote | null = null;
  let bestDistance = Infinity;
  const reach = Math.ceil((22 + minRadius) / CELL);
  const cx = Math.floor(x / CELL);
  const cy = Math.floor(y / CELL);
  for (let gx = cx - reach; gx <= cx + reach; gx++) {
    for (let gy = cy - reach; gy <= cy + reach; gy++) {
      for (const note of scene.grid.get(`${gx},${gy}`) ?? []) {
        const d = Math.hypot(note.x - x, note.y - y);
        if (
          d <= (capRadius ? minRadius : Math.max(note.r, minRadius)) &&
          d < bestDistance &&
          visible(note)
        ) {
          best = note;
          bestDistance = d;
        }
      }
    }
  }
  return best;
}

/** The island whose coast circle holds a world point. */
export function hitIsland(world: WorldLayout, x: number, y: number): Island | null {
  for (const island of world.islands) {
    if (Math.hypot(island.cx - x, island.cy - y) <= island.r) return island;
  }
  return null;
}

/** The group whose circle holds a world point. */
export function hitGroup(world: WorldLayout, x: number, y: number): Group | null {
  return world.groups?.find((g) => Math.hypot(g.cx - x, g.cy - y) <= g.r) ?? null;
}

/** A source the loaded notes can cite, and the notes that do. */
export interface SourceEntry {
  key: string;
  vault: string;
  path: string;
  title: string;
  /** The citation of each citing note the filters show, in note order. */
  citations: SceneEdge[];
}

/** The sources of the loaded vaults that are `inScope`: the most cited first. */
export function sourcesOf(
  scene: Scene,
  inScope: (vault: string) => boolean,
  visible: (note: PlacedNote) => boolean,
): SourceEntry[] {
  const entries = new Map<string, SourceEntry>();
  for (const [id, layout] of scene.vaults) {
    if (!inScope(id)) continue;
    for (const { path, title } of layout.shelf) {
      const key = noteKey(id, path);
      entries.set(key, { key, vault: id, path, title, citations: [] });
    }
  }
  for (const edge of scene.edges) {
    if (edge.kind !== 'citation' || !edge.toShelf || !visible(edge.from)) continue;
    entries.get(noteKey(edge.toShelf.vault, edge.toShelf.path))?.citations.push(edge);
  }
  return [...entries.values()].sort(
    (a, b) =>
      b.citations.length - a.citations.length ||
      (a.title < b.title ? -1 : a.title > b.title ? 1 : a.key < b.key ? -1 : 1),
  );
}

export interface Filters {
  /** Vaults whose notes are hidden. */
  hiddenVaults: ReadonlySet<string>;
  /** Only notes under this top folder, of the focused vault. */
  folder: string | null;
  /** Only notes with a line of one of these provenances; empty for all. */
  prov: ReadonlySet<ProvKey>;
  /** Only notes with a line by one of these author kinds; empty for all. */
  kinds: ReadonlySet<KindKey>;
  /** Only notes with a line of one of these categories; empty for all. */
  categories: ReadonlySet<string>;
  /** Only notes with a drifted code anchor. */
  drifted: boolean;
  /** Only notes with a superseded line. */
  superseded: boolean;
}

export const NO_FILTERS: Filters = {
  hiddenVaults: new Set(),
  folder: null,
  prov: new Set(),
  kinds: new Set(),
  categories: new Set(),
  drifted: false,
  superseded: false,
};

export function activeFilterCount(filters: Filters): number {
  return (
    filters.hiddenVaults.size +
    (filters.folder === null ? 0 : 1) +
    filters.prov.size +
    filters.kinds.size +
    filters.categories.size +
    (filters.drifted ? 1 : 0) +
    (filters.superseded ? 1 : 0)
  );
}

/** Whether filters let a note be drawn. Filters hide notes; they do not move them. */
export function passes(filters: Filters, placed: PlacedNote, focusedVault: string | null): boolean {
  return passesNote(filters, placed.note, placed.folder, focusedVault);
}

/** The top folder of a note's path: "" for a note at the vault's top. */
export function topFolder(path: string): string {
  const slash = path.indexOf('/');
  return slash < 0 ? '' : path.slice(0, slash);
}

/** `passes` for a note not drawn yet (its vault is still listing), by its top folder. */
export function passesNote(
  filters: Filters,
  note: GraphNote,
  folder: string,
  focusedVault: string | null,
): boolean {
  if (filters.hiddenVaults.has(note.vault)) return false;
  if (filters.folder !== null && note.vault === focusedVault && folder !== filters.folder) {
    return false;
  }
  if (filters.prov.size > 0 && ![...filters.prov].some((p) => note.prov[p] > 0)) return false;
  if (filters.kinds.size > 0 && ![...filters.kinds].some((k) => note.kinds[k] > 0)) return false;
  if (filters.categories.size > 0 && !note.categories.some((c) => filters.categories.has(c))) {
    return false;
  }
  if (filters.drifted && note.drifted === 0) return false;
  if (filters.superseded && note.superseded === 0) return false;
  return true;
}

/**
 * Whether an edge is drawn on the chosen date (spec 8.1): a relation when both notes
 * have a line valid then. Citation and anchor edges come from the server already cut
 * to the lines valid on `as_of`.
 */
export function edgeValidOn(edge: SceneEdge, asOf: string | null): boolean {
  if (asOf === null || edge.kind !== 'relation') return true;
  return edge.from.note.valid_lines > 0 && (edge.toNote?.note.valid_lines ?? 0) > 0;
}

/** The note, its folder, and the notes one edge away (spec 8.1, neighbourhood focus). */
export function neighbourhood(scene: Scene, key: string): Set<string> {
  const note = scene.notes.get(key);
  const set = new Set<string>();
  if (!note) return set;
  set.add(key);
  const layout = scene.vaults.get(note.note.vault);
  for (const other of layout?.folders.find((f) => f.path === note.folder)?.notes ?? []) {
    set.add(other.key);
  }
  for (const edge of scene.edgesByNote.get(key) ?? []) {
    set.add(edge.from.key);
    if (edge.toNote) set.add(edge.toNote.key);
  }
  return set;
}

/** The notes of a note's folder, in path order. */
export function folderSiblings(scene: Scene, key: string): PlacedNote[] {
  const note = scene.notes.get(key);
  if (!note) return [];
  const folder = scene.vaults.get(note.note.vault)?.folders.find((f) => f.path === note.folder);
  return [...(folder?.notes ?? [])].sort((a, b) =>
    a.note.path < b.note.path ? -1 : a.note.path > b.note.path ? 1 : 0,
  );
}

/** The relations that start at a note, named "<type> <target title>" (spec 11). */
export function relationsOf(
  scene: Scene,
  key: string,
): Array<{ text: string; target: PlacedNote }> {
  return (scene.edgesByNote.get(key) ?? [])
    .filter((e) => e.kind === 'relation' && e.from.key === key && e.toNote)
    .map((e) => ({
      text: `${e.name ?? 'relates_to'} ${e.toNote?.note.title ?? ''}`,
      target: e.toNote as PlacedNote,
    }));
}

/** The bounds of a set of notes, padded by their radii. */
export function boundsOf(notes: Iterable<PlacedNote>) {
  let minX = Infinity;
  let minY = Infinity;
  let maxX = -Infinity;
  let maxY = -Infinity;
  for (const n of notes) {
    minX = Math.min(minX, n.x - n.r - 24);
    minY = Math.min(minY, n.y - n.r - 24);
    maxX = Math.max(maxX, n.x + n.r + 24);
    maxY = Math.max(maxY, n.y + n.r + 24);
  }
  return Number.isFinite(minX) ? { minX, minY, maxX, maxY } : null;
}
