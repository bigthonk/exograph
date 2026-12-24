// The repositories on the map (issue 565): each has a place of its own whether or not a
// note points at it, a name no other name covers, and a mark that opens its code.

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { fitBounds, worldToScreen, type Camera } from './camera';
import { AtlasEngine, type EngineInputs } from './engine';
import { layoutGroups } from './layout';
import { planFrame, type FrameState, type Label } from './lod';
import { NO_FILTERS, buildScene, buildWorld, hitReef } from './model';
import { quietCanvas } from './test-helpers';

const VAULTS = [
  { id: 'org', notes: 3 },
  { id: 'team/platform', notes: 400 },
];
const viewport = { width: 1280, height: 800 };
const names = (n: number) =>
  Array.from({ length: n }, (_, i) => `acme/repository-${String(i).padStart(3, '0')}`);
const state = (patch: Partial<FrameState> = {}): FrameState => ({
  selected: null,
  hovered: null,
  focusedVault: null,
  neighbourhood: null,
  filters: NO_FILTERS,
  asOf: null,
  ...patch,
});
const plan = (repos: string[], patch: Partial<FrameState> = {}, camera?: Camera) => {
  const scene = buildScene(buildWorld(VAULTS, repos), []);
  return planFrame(
    scene,
    camera ?? fitBounds(scene.world.bounds, viewport),
    viewport,
    state(patch),
  );
};
const overlap = (a: Label, b: Label) =>
  Math.abs(a.x - b.x) * 2 < a.width + b.width && Math.abs(a.y - b.y) * 2 < a.height + b.height;

describe('the places of the repositories', () => {
  const sized = (...notes: number[]) => notes.map((n, i) => ({ id: `v${String(i)}`, notes: n }));
  it.each([
    [1, VAULTS],
    [8, VAULTS],
    [48, VAULTS],
    [200, VAULTS],
    // Large islands side by side reach past an ellipse round them all.
    [1, sized(5000, 5000)],
    [48, sized(5000, 5000)],
    [48, sized(4000, 4000, 4000)],
    [48, sized(3000, 2500, 2000, 1000, 500, 20, 5)],
  ])('are apart, clear of the vaults and in the fit view: %i, %o', (count, vaults) => {
    const world = buildWorld(vaults, names(count));
    expect(world.reefs.map((r) => r.repo).sort()).toEqual(names(count));
    for (const [i, a] of world.reefs.entries()) {
      for (const b of world.reefs.slice(i + 1)) {
        expect(Math.hypot(a.x - b.x, a.y - b.y)).toBeGreaterThan(a.r + b.r);
      }
      for (const island of world.islands) {
        expect(Math.hypot(a.x - island.cx, a.y - island.cy)).toBeGreaterThan(a.r + island.r);
      }
      expect(a.x - a.r).toBeGreaterThanOrEqual(world.bounds.minX);
      expect(a.x + a.r).toBeLessThanOrEqual(world.bounds.maxX);
      expect(a.y - a.r).toBeGreaterThanOrEqual(world.bounds.minY);
      expect(a.y + a.r).toBeLessThanOrEqual(world.bounds.maxY);
    }
  });

  // One vault that holds notes is drawn as its folders (issue 564).
  const folders = (...notes: number[]) =>
    notes.map((n, i) => ({ path: `folder-${String(i)}`, notes: n }));
  const grouped = (count: number, sizes: number[], tall = false) =>
    layoutGroups([{ id: 'org', notes: 1 }], 'org', folders(...sizes), names(count), tall);
  it.each([
    [1, [3], false],
    [8, [40, 157, 12, 90], false],
    [48, [2000, 2000, 2000], false],
    [48, [2000, 5, 1, 900], false],
    [2, [40, 157, 12, 90], true],
    [48, [40, 157, 12, 90], true],
    [48, [2000, 2000, 2000], true],
  ])('are apart and clear of the groups of one vault: %i, %j, tall %s', (count, sizes, tall) => {
    const world = grouped(count, sizes, tall);
    expect(world.reefs).toHaveLength(count);
    for (const [i, a] of world.reefs.entries()) {
      for (const b of world.reefs.slice(i + 1)) {
        expect(Math.hypot(a.x - b.x, a.y - b.y)).toBeGreaterThan(a.r + b.r);
      }
      for (const group of world.groups ?? []) {
        expect(Math.hypot(a.x - group.cx, a.y - group.cy)).toBeGreaterThan(a.r + group.r);
      }
      expect(a.x - a.r).toBeGreaterThanOrEqual(world.bounds.minX);
      expect(a.x + a.r).toBeLessThanOrEqual(world.bounds.maxX);
      expect(a.y - a.r).toBeGreaterThanOrEqual(world.bounds.minY);
      expect(a.y + a.r).toBeLessThanOrEqual(world.bounds.maxY);
    }
  });

  it.each([1, 2, 12, 48])('have names that cover no name or count of a group: %i', (count) => {
    // A phone, where the names have least room, from the fit view inwards.
    const phone = { width: 356, height: 316 };
    const scene = buildScene(grouped(count, [40, 157, 12, 90, 30], true), []);
    const fit = fitBounds(scene.world.bounds, phone);
    let names = 0;
    for (const zoom of [1, 1.3, 1.7, 2.2]) {
      const drawn = planFrame(scene, { ...fit, zoom: fit.zoom * zoom }, phone, state());
      const labels = drawn.reefs.flatMap((r) => (r.label ? [r.label] : []));
      const texts = drawn.groups.flatMap((g) => [g.name, g.count]).filter((l) => l !== null);
      expect(texts.length).toBeGreaterThan(0);
      for (const a of labels) for (const b of texts) expect(overlap(a, b)).toBe(false);
      names += labels.length;
    }
    expect(names).toBeGreaterThan(0);
  });

  it('are there when no vault is', () => {
    expect(buildWorld([], names(3)).reefs).toHaveLength(3);
  });
});

describe('the names of the repositories', () => {
  it('never cover one another, and every repository is drawn', () => {
    const { reefs } = plan(names(48));
    expect(reefs).toHaveLength(48);
    const labels = reefs.flatMap((r) => (r.label ? [r.label] : []));
    expect(labels.length).toBeGreaterThan(0);
    for (const [i, a] of labels.entries()) {
      for (const b of labels.slice(i + 1)) expect(overlap(a, b)).toBe(false);
    }
  });

  it('include that of the repository pointed at, wherever it is', () => {
    const small: Camera = {
      ...fitBounds(buildWorld(VAULTS, names(48)).bounds, viewport),
      zoom: 0.15,
    };
    const hidden = plan(names(48), {}, small).reefs.find((r) => r.label === null);
    if (!hidden) throw new Error('every name fits: nothing to test');
    const { reefs } = plan(names(48), { repo: hidden.reef.repo }, small);
    expect(reefs.find((r) => r.reef.repo === hidden.reef.repo)?.label?.text).toBe(hidden.reef.repo);
  });

  it('are the ones given, as wide as they read, and not the ids', () => {
    const long = `localhost/home/ada/${'deep/'.repeat(20)}my-project`;
    const repoName = (id: string) => (id === long ? 'my-project' : id);
    const label = (patch: Partial<FrameState>) => plan([long], patch).reefs[0]?.label;
    expect(label({ repoName })?.text).toBe('my-project');
    const [named, whole] = [label({ repoName, repo: long }), label({ repo: long })];
    expect(whole?.text).toBe(long);
    expect(named?.width).toBeLessThan(120);
    expect(whole?.width).toBeGreaterThan(600);
  });
});

describe('a press on the map', () => {
  let engine: AtlasEngine;
  let canvas: HTMLCanvasElement;
  const onOpenRepo = vi.fn();
  const world = buildWorld(VAULTS, names(2));
  const inputs: EngineInputs = {
    scene: buildScene(world, []),
    selected: null,
    focusedVault: null,
    completeVaults: new Set(),
    neighbourhood: null,
    filters: NO_FILTERS,
    asOf: null,
    treeFocus: null,
    lineMarks: null,
    extraEdges: [],
    counts: new Map(),
    onSelectNote: vi.fn(),
    onFocusVault: vi.fn(),
    onFocusNote: vi.fn(),
    onOpenNote: vi.fn(),
    onView: vi.fn(),
    onOpenRepo,
  };

  beforeEach(() => {
    quietCanvas();
    vi.clearAllMocks();
    document.documentElement.style.setProperty('--duration-slow', '0ms');
    const box = document.createElement('div');
    const rect = () => new DOMRect(0, 0, viewport.width, viewport.height);
    vi.spyOn(box, 'getBoundingClientRect').mockImplementation(rect);
    canvas = document.createElement('canvas');
    vi.spyOn(canvas, 'getBoundingClientRect').mockImplementation(rect);
    canvas.setPointerCapture = () => {};
    engine = new AtlasEngine(canvas, box, inputs);
  });
  afterEach(() => {
    engine.dispose();
    document.documentElement.style.removeProperty('--duration-slow');
  });

  const press = (x: number, y: number) => {
    const at = { clientX: x, clientY: y, button: 0, pointerId: 1, bubbles: true };
    canvas.dispatchEvent(new PointerEvent('pointermove', at));
    canvas.dispatchEvent(new PointerEvent('pointerdown', at));
    canvas.dispatchEvent(new PointerEvent('pointerup', at));
  };

  it('opens the repository its mark is under, and nothing else', () => {
    const [reef] = world.reefs;
    if (!reef) throw new Error('no repository');
    const at = worldToScreen(fitBounds(world.bounds, viewport), viewport, reef.x, reef.y);
    press(at.x, at.y);
    expect(onOpenRepo.mock.calls).toEqual([[reef.repo]]);
    expect(inputs.onFocusVault).not.toHaveBeenCalled();
  });

  it('opens none on a vault', () => {
    const island = world.islands[0];
    if (!island) throw new Error('no vault');
    const at = worldToScreen(fitBounds(world.bounds, viewport), viewport, island.cx, island.cy);
    press(at.x, at.y);
    expect(onOpenRepo).not.toHaveBeenCalled();
  });

  it('tells a repository from a group, where one vault is drawn as its folders', () => {
    const folders = [
      { path: 'a', notes: 40 },
      { path: 'b', notes: 9 },
    ];
    const grouped = layoutGroups([{ id: 'org', notes: 49 }], 'org', folders, names(2));
    const onFocusFolder = vi.fn();
    engine.update({ ...inputs, scene: buildScene(grouped, []), onFocusFolder });
    const [reef] = grouped.reefs;
    const [group] = grouped.groups ?? [];
    if (!reef || !group) throw new Error('nothing to press');
    const camera = fitBounds(grouped.bounds, viewport);
    const mark = worldToScreen(camera, viewport, reef.x, reef.y);
    press(mark.x, mark.y);
    expect(onOpenRepo.mock.calls).toEqual([[reef.repo]]);
    expect(onFocusFolder).not.toHaveBeenCalled();
    const land = worldToScreen(camera, viewport, group.cx, group.cy);
    press(land.x, land.y);
    expect(onFocusFolder.mock.calls).toEqual([['org', group.path]]);
    expect(onOpenRepo).toHaveBeenCalledTimes(1);
  });

  it('is taken by the nearest mark, within a reach that suits a finger', () => {
    const [reef] = world.reefs;
    if (!reef) throw new Error('no repository');
    expect(hitReef(world, reef.x + reef.r + 10, reef.y, 12)).toBeNull();
    expect(hitReef(world, reef.x + reef.r + 10, reef.y, reef.r + 12)).toBe(reef);
  });

  it('comes after a fit that takes in repositories which arrived late', () => {
    const without = buildWorld(VAULTS, []);
    engine.dispose();
    const box = canvas.ownerDocument.createElement('div');
    vi.spyOn(box, 'getBoundingClientRect').mockImplementation(
      () => new DOMRect(0, 0, viewport.width, viewport.height),
    );
    engine = new AtlasEngine(canvas, box, { ...inputs, scene: buildScene(without, []) });
    expect(engine.zoom).toBe(fitBounds(without.bounds, viewport).zoom);
    engine.update(inputs);
    expect(engine.zoom).toBe(fitBounds(world.bounds, viewport).zoom);
    // Not once the person has moved the map.
    engine.zoomBy(1.25);
    const mine = engine.zoom;
    engine.update({ ...inputs, scene: buildScene(buildWorld(VAULTS, names(40)), []) });
    expect(engine.zoom).toBe(mine);
  });
});
