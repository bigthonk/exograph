// One vault that holds notes: its folders take the place of its island (design spec 8.1).

import { describe, expect, it } from 'vitest';

import { fitBounds, worldToScreen, type Viewport } from './camera';
import { answerFromWorld, makeFixtureWorld } from './fixture';
import { layoutGroups } from './layout';
import { planFrame, type FrameState, type Label } from './lod';
import {
  NO_FILTERS,
  buildScene,
  hitGroup,
  loadedOn,
  onlyVault,
  sourcesOf,
  type Scene,
} from './model';

const VAULTS = [
  { id: 'org', notes: 500 },
  { id: 'person/mira', notes: 0 },
];
const FOLDERS = [
  { path: '', notes: 2 },
  { path: 'decisions', notes: 111 },
  { path: 'glossary', notes: 41 },
  { path: 'incidents', notes: 70 },
  { path: 'people', notes: 30 },
  { path: 'runbooks', notes: 91 },
  { path: 'services', notes: 155 },
];
const LAPTOP: Viewport = { width: 836, height: 440 };
const PHONE: Viewport = { width: 356, height: 410 };

const state = (patch: Partial<FrameState> = {}): FrameState => ({
  selected: null,
  hovered: null,
  focusedVault: 'org',
  neighbourhood: null,
  filters: NO_FILTERS,
  asOf: null,
  ...patch,
});

function sceneOf(day: string | null = null, listed: string | null = day): Scene {
  const fixture = makeFixtureWorld(['org'], 300);
  const answer = answerFromWorld(fixture, { vault: 'org' }, { pageSize: 100_000 });
  const vault = answer.vaults[0];
  const folders = vault?.folders ?? [];
  const world = layoutGroups(
    [{ id: 'org', notes: 300 }],
    'org',
    folders.map((f) => ({ path: f.path, notes: f.notes.length })),
    fixture.reefs,
  );
  const org = { id: 'org', folders, sources: vault?.sources ?? [], edges: answer.edges };
  return buildScene(world, loadedOn(day, [{ ...org, asOf: listed }]));
}

const crossing = (labels: Label[]) =>
  labels.flatMap((a, i) =>
    labels
      .slice(i + 1)
      .filter(
        (b) =>
          Math.abs(a.x - b.x) < (a.width + b.width) / 2 - 8 &&
          Math.abs(a.y - b.y) < (a.height + b.height) / 2 - 2,
      )
      .map((b) => `${a.text} / ${b.text}`),
  );

describe('which vault is the only one', () => {
  it('is the one that holds notes, whatever empty ones the person also reads', () => {
    expect(onlyVault(VAULTS)).toBe('org');
    expect(
      onlyVault([
        { id: 'org', notes: 1 },
        { id: 'team/pay', notes: 1 },
      ]),
    ).toBeNull();
    expect(onlyVault([{ id: 'org', notes: 0 }])).toBeNull();
    expect(onlyVault([])).toBeNull();
  });
});

describe('the first view of one vault', () => {
  it.each([
    ['a laptop', LAPTOP, false],
    ['a phone', PHONE, true],
  ] as const)('names every group with its count, none over another, on %s', (_, viewport, tall) => {
    const world = layoutGroups(VAULTS, 'org', FOLDERS, ['example.test/harbor/api'], tall);
    const scene = buildScene(world, []);
    const plan = planFrame(scene, fitBounds(world.bounds, viewport), viewport, state());
    expect(plan.groups.map((g) => g.name?.text)).toEqual([
      'Top level',
      ...FOLDERS.slice(1).map((f) => f.path),
    ]);
    expect(plan.groups.map((g) => g.count?.text)).toEqual(FOLDERS.map((f) => `${f.notes} notes`));
    expect(
      crossing(plan.groups.flatMap((g) => [g.name, g.count]).filter((l) => l !== null)),
    ).toEqual([]);
    expect(plan.sources).toEqual([]);
  });

  it('writes no name over another, however long they are', () => {
    const long = [
      { path: 'a'.repeat(72), notes: 250 },
      { path: 'b'.repeat(28), notes: 250 },
      { path: 'c'.repeat(40), notes: 30 },
    ];
    const world = layoutGroups([{ id: 'org', notes: 530 }], 'org', long, []);
    const scene = buildScene(world, []);
    for (const viewport of [LAPTOP, PHONE])
      for (const zoom of [0.2, 0.3, 0.45, 0.69]) {
        const camera = { ...fitBounds(world.bounds, viewport), zoom };
        const plan = planFrame(scene, camera, viewport, state());
        const labels = plan.groups.flatMap((g) => [g.name, g.count]).filter((l) => l !== null);
        expect(crossing(labels)).toEqual([]);
        // Wherever a group is whole in view and has room for a few letters, it is named.
        const inView = plan.groups.filter(({ group: g }) => {
          const at = worldToScreen(camera, viewport, g.cx, g.cy);
          const r = g.r * zoom;
          return r >= 40 && at.x > r && at.y > r && at.x + r < viewport.width;
        });
        for (const g of inView) expect(g.name).not.toBeNull();
      }
  });

  it('keeps groups clear of each other, larger for more notes, the same each time', () => {
    const world = layoutGroups(VAULTS, 'org', FOLDERS, []);
    const groups = world.groups ?? [];
    for (const [i, a] of groups.entries())
      for (const b of groups.slice(i + 1))
        expect(Math.hypot(a.cx - b.cx, a.cy - b.cy)).toBeGreaterThan(a.r + b.r);
    const r = (path: string) => groups.find((g) => g.path === path)?.r ?? 0;
    expect(r('services')).toBeGreaterThan(r('decisions'));
    expect(layoutGroups(VAULTS, 'org', FOLDERS, []).groups).toEqual(groups);
  });

  it('finds the group under a point', () => {
    const world = layoutGroups(VAULTS, 'org', FOLDERS, []);
    const group = world.groups?.[3];
    if (!group) throw new Error('no group');
    expect(hitGroup(world, group.cx, group.cy)?.path).toBe(group.path);
    expect(hitGroup(world, 1e6, 0)).toBeNull();
  });
});

describe('the notes of a group', () => {
  it('stand on it, and show when it is in view and not before', () => {
    const scene = sceneOf();
    for (const note of scene.notes.values()) {
      const group = scene.world.groups?.find((g) => g.path === note.folder);
      if (!group) throw new Error('no group');
      expect(Math.hypot(note.x - group.cx, note.y - group.cy) + note.r).toBeLessThan(group.r);
    }
    const camera = { ...fitBounds(scene.world.bounds, LAPTOP), zoom: 0.4 };
    expect(planFrame(scene, camera, LAPTOP, state()).discs).toEqual([]);
    const path = scene.world.groups?.find((g) => g.count > 5)?.path ?? '';
    const open = planFrame(scene, camera, LAPTOP, state({ openGroup: path }));
    expect(open.discs.length).toBeGreaterThan(0);
    expect(open.discs.every((n) => n.folder === path)).toBe(true);
  });

  it('are counted as the filters leave them', () => {
    const scene = sceneOf();
    const filters = { ...NO_FILTERS, drifted: true };
    const plan = planFrame(
      scene,
      fitBounds(scene.world.bounds, { width: 1400, height: 900 }),
      { width: 1400, height: 900 },
      state({ filters }),
    );
    const texts = plan.groups.map((g) => g.count?.text ?? '');
    expect(texts.some((t) => /^\d+ of \d+ notes$/.test(t))).toBe(true);
  });
});

const inOrg = (id: string) => id === 'org';

describe('the sources', () => {
  it('list who cites them, most cited first, as the filters allow', () => {
    const scene = sceneOf();
    const all = sourcesOf(scene, inOrg, () => true);
    const counts = all.map((s) => s.citations.length);
    expect(counts).toEqual([...counts].sort((a, b) => b - a));
    const first = all[0];
    const citing = first?.citations[0]?.from;
    if (!first || !citing) throw new Error('no cited source');
    const without = sourcesOf(scene, inOrg, (n) => n.key !== citing.key);
    expect(without).toHaveLength(all.length);
    expect(without.find((s) => s.key === first.key)?.citations).toHaveLength(
      first.citations.length - 1,
    );
    expect(
      sourcesOf(
        scene,
        (id) => id !== 'org',
        () => true,
      ),
    ).toEqual([]);
  });

  it('are neither in the panel nor on the map while the listing is of another day', () => {
    const now = sceneOf();
    const day = '2026-10-20';
    const stale = sceneOf(day, null);
    const cited = sourcesOf(now, inOrg, () => true)[0]?.citations[0]?.from;
    if (!cited) throw new Error('no cited source');
    const hover = (scene: Scene, asOf: string | null) =>
      planFrame(
        scene,
        { x: cited.x, y: cited.y, zoom: 2 },
        LAPTOP,
        state({ hovered: cited.key, asOf }),
      );
    expect(hover(now, null).sources.length).toBeGreaterThan(0);
    expect(hover(stale, day).sources).toEqual([]);
    expect(hover(stale, day).edges.filter((e) => e.kind !== 'relation')).toEqual([]);
    expect(sourcesOf(stale, inOrg, () => true)).toEqual([]);
    // Its notes stay where they are, and its relations with them.
    const places = (scene: Scene) => [...scene.notes.values()].map((n) => [n.key, n.x, n.y]);
    expect(places(stale)).toEqual(places(now));
    expect(stale.edges.length).toBe(now.edges.filter((e) => e.kind === 'relation').length);
    // Listed for that day, all is there again.
    expect(sourcesOf(sceneOf(day), inOrg, () => true).length).toBeGreaterThan(0);
  });

  it('are on the map only at the end of a citation: the chosen one, with its notes', () => {
    const scene = sceneOf();
    const source = sourcesOf(scene, inOrg, () => true)[0];
    if (!source) throw new Error('no source');
    const camera = fitBounds(scene.world.bounds, LAPTOP);
    const plan = planFrame(
      scene,
      camera,
      LAPTOP,
      state({
        neighbourhood: new Set(source.citations.map((e) => e.from.key)),
        extraEdges: source.citations,
      }),
    );
    expect(plan.sources.map((s) => s.cell.path)).toEqual([source.path]);
    expect(new Set(plan.edges)).toEqual(new Set(source.citations));
    expect(new Set(plan.discs.map((n) => n.key))).toEqual(
      new Set(source.citations.map((e) => e.from.key)),
    );
  });
});
