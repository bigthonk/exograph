// A read-only rendering profile (issue 423): what each stage of the production Atlas
// costs on a vault's real answers, from the answers to a painted frame. It calls the
// production functions as they are and changes none of them. It also times them on more
// notes than the page holds (MEMORY_CAP), which shows what lifting that cap would cost,
// and the prototype's scene on the same notes.

import type { Camera, Viewport } from '../../camera';
import type { VaultState } from '../../data';
import type { VaultKind } from '../../layout';
import { planFrame } from '../../lod';
import { buildScene, buildWorld, NO_FILTERS, type Scene } from '../../model';
import { drawFrame, type Palette } from '../../render';
import { folderRowId, treeRows, vaultRowId } from '../../tree';
import type { GraphEdge, GraphFolder, GraphNote } from '../../types';
import { buildStableScene } from './scene';
import { stableWorld, type FolderCount } from './stable-layout';

export interface ProfileInput {
  /** Every readable vault with its count, from the overview. */
  vaults: ReadonlyArray<{ id: string; notes: number }>;
  reefs: readonly string[];
  /** The vault profiled, and everything its listing gave. */
  vault: string;
  folders: readonly GraphFolder[];
  folderIndex: readonly FolderCount[] | null;
  sources: ReadonlyArray<{ path: string; title: string }>;
  edges: readonly GraphEdge[];
}

export interface StageTime {
  stage: string;
  /** Notes of the vault the stage was given. */
  notes: number;
  /** Mean of `runs` runs, in milliseconds. */
  ms: number;
  runs: number;
  /** What the stage produced, to check it did the work: discs planned, rows listed. */
  out: number;
}

/** The zooms a frame is planned and painted at: one in each level of detail (spec 8.1). */
export const ZOOMS: ReadonlyArray<readonly [zoom: number, label: string]> = [
  [0.2, 'islands only'],
  [0.35, 'discs'],
  [0.7, 'titles and edges'],
  [1.21, 'glyphs'],
];

/**
 * A stage is repeated until its runs have taken this long, so a fast one is not lost in
 * the clock's steps, and at least this often, so a slow one is not a single sample.
 */
const MIN_MS = 40;
const MIN_RUNS = 3;
const MAX_RUNS = 500;

/**
 * The mean time of `work` over its runs. Only `work` is on the clock: `after` runs off
 * it after each run. A frame that is painted but not read back leaves its drawing with
 * the browser, which does it when enough has piled up; `after` makes it draw at once,
 * so no run pays for the drawing of the runs before it.
 */
function time(
  work: () => number,
  after: () => void = () => undefined,
): { ms: number; runs: number; out: number } {
  // Once unmeasured: the first call pays for compiling the code.
  let out = work();
  after();
  let runs = 0;
  let spent = 0;
  while (runs < MAX_RUNS && (runs < MIN_RUNS || spent < MIN_MS)) {
    const from = performance.now();
    out = work();
    spent += performance.now() - from;
    after();
    runs += 1;
  }
  return { ms: spent / runs, runs, out };
}

const byPath = <T extends { path: string }>(a: T, b: T) =>
  a.path < b.path ? -1 : a.path > b.path ? 1 : 0;

/** The first `limit` notes of a listing, in the order its pages bring them: by path. */
export function firstNotes(folders: readonly GraphFolder[], limit: number): GraphFolder[] {
  const all: Array<{ folder: string; note: GraphNote }> = [];
  for (const folder of folders)
    for (const note of folder.notes) all.push({ folder: folder.path, note });
  all.sort((a, b) => byPath(a.note, b.note));
  const kept = new Map<string, GraphNote[]>();
  for (const { folder, note } of all.slice(0, limit)) {
    const list = kept.get(folder);
    if (list) list.push(note);
    else kept.set(folder, [note]);
  }
  return [...kept].map(([path, notes]) => ({ path, notes })).sort(byPath);
}

/**
 * Plans and paints a frame as the engine does. The browser only records the drawing
 * here and does it later, off this clock; with `finish`, a pixel is read back first, so
 * the drawing itself is in the time too.
 */
function paint(
  ctx: CanvasRenderingContext2D,
  scene: Scene,
  camera: Camera,
  viewport: Viewport,
  palette: Palette,
  focused: string,
  counts: ReadonlyMap<string, number>,
  finish: boolean,
): number {
  const plan = planFrame(scene, camera, viewport, {
    selected: null,
    hovered: null,
    focusedVault: focused,
    neighbourhood: null,
    filters: NO_FILTERS,
    asOf: null,
  });
  drawFrame(ctx, {
    plan,
    camera,
    viewport,
    dpr: 1,
    palette,
    selected: null,
    hovered: null,
    treeFocus: null,
    neighbourhood: null,
    asOf: null,
    lineMarks: null,
    pulses: [],
    counts,
    reefs: scene.world.reefs,
    shelves: new Map([...scene.vaults].map(([id, v]) => [id, v.shelf])),
    kinds: new Map<string, VaultKind>(scene.world.islands.map((i) => [i.id, i.kind])),
  });
  if (finish) ctx.getImageData(0, 0, 1, 1);
  return plan.discs.length;
}

/**
 * Times every stage on the first `size` notes of the vault, for each size. `ctx` is a
 * canvas of the viewport's size; `palette` the colours the page reads from its tokens.
 */
export function runProfile(
  input: ProfileInput,
  sizes: readonly number[],
  ctx: CanvasRenderingContext2D,
  viewport: Viewport,
  palette: Palette,
): StageTime[] {
  const times: StageTime[] = [];
  const counts = new Map(input.vaults.map((v) => [v.id, v.notes]));
  for (const size of sizes) {
    const folders = firstNotes(input.folders, size);
    const notes = folders.reduce((sum, f) => sum + f.notes.length, 0);
    const held = new Set(folders.flatMap((f) => f.notes.map((note) => note.path)));
    const edges = input.edges.filter((e) => held.has(e.from.note));
    const loaded = { id: input.vault, folders, sources: input.sources, edges };
    const record = (stage: string, work: () => number, after?: () => void) => {
      times.push({ stage, notes, ...time(work, after) });
    };
    // Makes the browser finish what was painted.
    const flush = () => {
      ctx.getImageData(0, 0, 1, 1);
    };

    record(
      'islands laid out (buildWorld)',
      () => buildWorld(input.vaults, input.reefs).islands.length,
    );
    const world = buildWorld(input.vaults, input.reefs);
    record(
      'scene built, production layout (buildScene)',
      () => buildScene(world, [loaded]).notes.size,
    );
    const steady = stableWorld(input.vaults, input.reefs);
    record(
      'scene built, prototype stable layout',
      () => buildStableScene(steady, [{ ...loaded, folderIndex: input.folderIndex }]).notes.size,
    );

    const state: VaultState = {
      status: 'ready',
      folders,
      folderIndex: input.folderIndex,
      sources: input.sources,
      edges,
      loaded: notes,
      total: counts.get(input.vault) ?? notes,
      folder: null,
      partial: false,
      cut: false,
      error: null,
      notice: null,
    };
    const expanded = new Set([
      vaultRowId(input.vault),
      ...folders.map((f) => folderRowId(input.vault, f.path)),
    ]);
    record(
      'tree rows, every folder open (treeRows)',
      () =>
        treeRows({
          vaults: input.vaults,
          states: new Map([[input.vault, state]]),
          expanded,
          asOf: null,
          visible: () => true,
        }).length,
    );

    const scene = buildScene(world, [loaded]);
    const island = world.byId.get(input.vault);
    if (!island) continue;
    for (const [zoom, label] of ZOOMS) {
      const camera = { x: island.cx, y: island.cy, zoom };
      record(
        `frame planned at ${String(zoom)} (${label})`,
        () =>
          planFrame(scene, camera, viewport, {
            selected: null,
            hovered: null,
            focusedVault: input.vault,
            neighbourhood: null,
            filters: NO_FILTERS,
            asOf: null,
          }).discs.length,
      );
      record(
        `frame planned and painted at ${String(zoom)} (${label})`,
        () => paint(ctx, scene, camera, viewport, palette, input.vault, counts, false),
        flush,
      );
      record(`frame planned, painted and drawn by the browser at ${String(zoom)} (${label})`, () =>
        paint(ctx, scene, camera, viewport, palette, input.vault, counts, true),
      );
    }
  }
  return times;
}
