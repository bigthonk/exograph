// Where the notes of a listing sit in each layout, from the listing's answers alone: the
// production layout (../model.ts, unchanged) and the prototype's stable one. The
// benchmark compares the two before and after a write, and page by page, without a
// browser (issue 423: stable layout during updates).

import { MEMORY_CAP } from '../data';
import { buildScene, buildWorld, type LoadedVault } from '../model';
import type { Graph, GraphEdge, GraphFolder } from '../types';
import { displacement, type Displacement, type Place } from './displacement';
import { buildStableScene, type SeatMemory } from './progressive/scene';
import { stableWorld, type FolderCount } from './progressive/stable-layout';

export interface Listing extends LoadedVault {
  folderIndex: FolderCount[] | null;
  /** Notes kept, and notes in the vault. */
  loaded: number;
  total: number;
  /** The listing stopped at the cap. */
  partial: boolean;
}

export interface Overview {
  vaults: ReadonlyArray<{ id: string; notes: number }>;
  reefs: readonly string[];
}

/**
 * The pages of one vault's listing as the page holds them: merged by top folder, and
 * kept only up to `cap` notes, as the store does (../data.ts).
 */
export function mergePages(vault: string, pages: readonly Graph[], cap = MEMORY_CAP): Listing {
  const folders = new Map<string, GraphFolder>();
  const edges: GraphEdge[] = [];
  let sources: Listing['sources'] = [];
  let folderIndex: FolderCount[] | null = null;
  let loaded = 0;
  let total = 0;
  let partial = false;
  pages.forEach((page, at) => {
    const listed = page.vaults.find((v) => v.id === vault);
    if (!listed) return;
    total = listed.notes;
    if (at === 0) {
      sources = listed.sources ?? [];
      folderIndex = listed.folder_index?.map(({ path, notes }) => ({ path, notes })) ?? null;
    }
    for (const folder of listed.folders ?? []) {
      const take = Math.max(0, Math.min(folder.notes.length, cap - loaded));
      if (take < folder.notes.length) partial = true;
      if (take === 0) continue;
      const had = folders.get(folder.path);
      const notes = folder.notes.slice(0, take);
      folders.set(folder.path, {
        path: folder.path,
        notes: had ? [...had.notes, ...notes] : notes,
      });
      loaded += take;
    }
    edges.push(...page.edges);
    if (page.more && loaded >= cap) partial = true;
  });
  return {
    id: vault,
    folders: [...folders.values()].sort((a, b) => (a.path < b.path ? -1 : a.path > b.path ? 1 : 0)),
    sources,
    edges,
    folderIndex,
    loaded,
    total,
    partial,
  };
}

function places(notes: ReadonlyMap<string, Place>): Map<string, Place> {
  return new Map([...notes].map(([key, note]) => [key, { x: note.x, y: note.y, r: note.r }]));
}

/** Where the production layout puts a listing's notes; it keeps no memory of an earlier scene. */
export function productionPlaces(overview: Overview, listing: Listing): Map<string, Place> {
  const world = buildWorld(overview.vaults, overview.reefs);
  return places(buildScene(world, [listing]).notes);
}

/**
 * Where the prototype's stable layout puts them: with `memory`, as a page that has been
 * open since the scenes before this one; without it, as a page just loaded.
 */
export function stablePlaces(
  overview: Overview,
  listing: Listing,
  memory?: SeatMemory,
): Map<string, Place> {
  const world = stableWorld(overview.vaults, overview.reefs);
  return places(buildStableScene(world, [listing], memory).notes);
}

export interface Arrival {
  /** Pages after the first: each is one step. */
  steps: number;
  /** Notes placed by the last page. */
  notes: number;
  /** Notes placed before the last page: those a later page could move. */
  drawnBefore: number;
  /** Notes that were somewhere else after an earlier page than after the last. */
  movedAtLeastOnce: number;
  /** The step that moved the most notes. */
  worstStep: Displacement | null;
}

/**
 * What drawing a listing page by page would do to the notes already drawn: after each
 * page, how the notes of the pages before it moved.
 */
export function arrival(
  overview: Overview,
  vault: string,
  pages: readonly Graph[],
  layout: (overview: Overview, listing: Listing, memory?: SeatMemory) => Map<string, Place>,
  cap = MEMORY_CAP,
): Arrival {
  const memory: SeatMemory = new Map();
  const moved = new Set<string>();
  let worstStep: Displacement | null = null;
  let before: Map<string, Place> | null = null;
  let steps = 0;
  let drawnBefore = 0;
  for (let n = 1; n <= pages.length; n++) {
    const after = layout(overview, mergePages(vault, pages.slice(0, n), cap), memory);
    if (before) {
      steps += 1;
      drawnBefore = before.size;
      const step = displacement(before, after);
      if (!worstStep || step.moved > worstStep.moved) worstStep = step;
      for (const [key, was] of before) {
        const now = after.get(key);
        if (now && Math.hypot(now.x - was.x, now.y - was.y) > 0.5) moved.add(key);
      }
    }
    before = after;
  }
  return {
    steps,
    notes: before?.size ?? 0,
    drawnBefore,
    movedAtLeastOnce: moved.size,
    worstStep,
  };
}
