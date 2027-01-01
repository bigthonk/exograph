// Level of detail at 1,000 notes (design spec 8.1 and 17), what the scene keeps and
// drops, filters, the neighbourhood, and what a frame paints.

import { afterEach, describe, expect, it, vi } from 'vitest';

import tokens from '../theme/tokens.css?raw';
import { fitBounds, type Camera } from './camera';
import { answerFromWorld, makeFixtureWorld, type FixtureWorld } from './fixture';
import { drawGrowth } from './growth';
import { layoutGroups, noteKey, type Island } from './layout';
import {
  keptInside,
  lodFor,
  outsideBounds,
  overlaps,
  planFrame,
  type FrameState,
  type Label,
} from './lod';
import {
  NO_FILTERS,
  buildScene,
  buildWorld,
  edgeValidOn,
  hitNote,
  loadedOn,
  neighbourhood,
  passes,
  relationsOf,
  sceneCache,
  type LoadedVault,
  type Scene,
} from './model';
import { drawFrame, readPalette, type Palette } from './render';
import { RecordingPath, recordingContext, withPath2D } from './test-helpers';

const VAULTS = ['org', 'team/platform', 'team/payments', 'person/ada', 'agent/cursor-ada'];
const viewport = { width: 1280, height: 800 };

/** Every vault's notes, as GET /api/graph?vault= answers them. */
function loadedFrom(world: FixtureWorld): LoadedVault[] {
  return world.vaults.map((v) => {
    const answer = answerFromWorld(world, { vault: v.id }, { pageSize: 100_000 });
    const vault = answer.vaults[0];
    return {
      id: v.id,
      folders: vault?.folders ?? [],
      sources: vault?.sources ?? [],
      edges: answer.edges,
    };
  });
}

function sceneOf(notes = 1000): { scene: Scene; fixture: FixtureWorld } {
  const fixture = makeFixtureWorld(VAULTS, notes);
  const world = buildWorld(
    fixture.vaults.map((v) => ({ id: v.id, notes: v.notes.length })),
    fixture.reefs,
  );
  return { scene: buildScene(world, loadedFrom(fixture)), fixture };
}

const state = (patch: Partial<FrameState> = {}): FrameState => ({
  selected: null,
  hovered: null,
  focusedVault: null,
  neighbourhood: null,
  filters: NO_FILTERS,
  asOf: null,
  ...patch,
});

function at(scene: Scene, zoom: number, key?: string): Camera {
  const note = key ? scene.notes.get(key) : undefined;
  if (note) return { x: note.x, y: note.y, zoom };
  const fit = fitBounds(scene.world.bounds, viewport);
  return { ...fit, zoom };
}

it('keeps a vault in place when another finishes loading, until its listing or island changes', () => {
  const fixture = makeFixtureWorld(['org', 'team/platform'], 1200);
  const counts = fixture.vaults.map((v) => ({ id: v.id, notes: v.notes.length }));
  const world = buildWorld(counts, fixture.reefs);
  const loaded = loadedFrom(fixture);
  const first = loaded[0];
  if (!first) throw new Error('no vault');
  const cache = sceneCache();
  const single = buildScene(world, [first], cache);
  const initial = single.vaults.get(first.id);
  expect(initial?.shelf.length).toBeGreaterThan(0);
  const both = buildScene(world, loaded, cache);
  expect(both.vaults.size).toBe(2);
  expect(both.vaults.get(first.id)).toBe(initial);
  const local = single.edges.find((edge) => edge.toNote);
  if (!local) throw new Error('no local edge');
  expect(both.edges.includes(local)).toBe(true);
  const citation = single.edges.find((edge) => edge.toShelf);
  if (!citation) throw new Error('no citation');
  expect(both.edges.includes(citation)).toBe(true);
  const fresh = buildScene(world, loaded);
  expect(both.edges).toEqual(fresh.edges);
  expect(both.edgesByNote).toEqual(fresh.edgesByNote);
  // A relation across the water appears when its other end arrives and goes when it leaves.
  const across = (edge: Scene['edges'][number]) =>
    edge.from.note.vault === first.id && edge.toNote && edge.toNote.note.vault !== first.id;
  const other = loaded[1];
  const target = both.edges.find(across)?.toNote;
  if (!other || !target) throw new Error('no cross-vault link');
  const updated = { ...target.note, title: 'Updated' };
  const folders = other.folders.map((folder) => ({
    ...folder,
    notes: folder.notes.map((note) => (note.path === updated.path ? updated : note)),
  }));
  const refreshed = [first, { ...other, folders }];
  const next = buildScene(world, refreshed, cache);
  expect(next.edges.find(across)?.toNote?.note).toBe(updated);
  expect(next.edges).toEqual(buildScene(world, refreshed).edges);
  expect(buildScene(world, [first], cache).edges.some(across)).toBe(false);
  expect(buildScene(world, [{ ...first, sources: [] }], cache).vaults.get(first.id)?.shelf).toEqual(
    [],
  );
  expect(buildScene(world, [{ ...first, folders: [] }], cache).notes.size).toBe(0);
  const pending = () => loadedOn('2026-12-01', [{ ...first, asOf: null }]);
  const stale = buildScene(world, pending(), cache).vaults.get(first.id);
  expect(buildScene(world, pending(), cache).vaults.get(first.id)).toBe(stale);
  const changed = buildWorld(counts.slice(0, 1), fixture.reefs);
  const again = buildScene(world, [first], cache).vaults.get(first.id);
  expect(buildScene(changed, [first], cache).vaults.get(first.id)).not.toBe(again);
});

describe('level of detail', () => {
  it('switches at 0.35, 0.70 and above 1.20', () => {
    expect([0.15, 0.34, 0.35, 0.69, 0.7, 1.19, 1.2, 1.21, 4].map(lodFor)).toEqual([
      0, 0, 1, 1, 2, 2, 2, 3, 3,
    ]);
  });

  it('draws only islands, names and counts in the fit view of 1,000 notes', () => {
    const { scene } = sceneOf(1000);
    expect(scene.notes.size).toBeGreaterThanOrEqual(1000);
    const fit = fitBounds(scene.world.bounds, viewport);
    expect(fit.zoom).toBeLessThan(0.35);
    const plan = planFrame(scene, fit, viewport, state());
    expect(plan.lod).toBe(0);
    expect(plan.islands).toHaveLength(VAULTS.length);
    expect(plan.discs).toEqual([]);
    expect(plan.edges).toEqual([]);
    expect(plan.titles).toEqual([]);
    // Every island has clear sea beside it here, so every one is named.
    expect(plan.islands.every((i) => i.label !== null)).toBe(true);
  });

  it('draws folders and discs from 0.35, with edges only for the selection and its neighbourhood', () => {
    const { scene } = sceneOf(1000);
    const key = [...scene.edgesByNote.keys()].find(
      (k) => (scene.edgesByNote.get(k) ?? []).filter((e) => e.kind === 'relation').length > 1,
    );
    if (!key) throw new Error('no note with relations');
    const camera = at(scene, 0.5, key);
    const none = planFrame(scene, camera, viewport, state());
    expect(none.lod).toBe(1);
    expect(none.discs.length).toBeGreaterThan(20);
    expect(none.folders.length).toBeGreaterThan(0);
    expect(none.edges).toEqual([]);
    const selected = planFrame(scene, camera, viewport, state({ selected: key }));
    expect(selected.edges.length).toBeGreaterThan(0);
    const hood = neighbourhood(scene, key);
    expect(selected.edges.some((e) => e.from.key === key || e.toNote?.key === key)).toBe(true);
    expect(
      selected.edges.every(
        (e) =>
          e.from.key === key ||
          e.toNote?.key === key ||
          (hood.has(e.from.key) && (e.toNote === undefined || hood.has(e.toNote.key))),
      ),
    ).toBe(true);
    // Titles: the selection's, and those of folders with fewer than 8 notes.
    for (const { note } of selected.titles) {
      const folder = scene.vaults.get(note.note.vault)?.folders.find((f) => f.path === note.folder);
      expect(note.key === key || (folder?.notes.length ?? 99) < 8).toBe(true);
    }
    expect(selected.titles.some((t) => t.note.key === key)).toBe(true);
  });

  it('adds titles with room and the focused vault’s relation and anchor edges from 0.70', () => {
    const { scene } = sceneOf(1000);
    const vault = 'team/payments';
    const island = scene.world.byId.get(vault) as Island;
    const camera = { x: island.cx, y: island.cy, zoom: 0.9 };
    const plan = planFrame(scene, camera, viewport, state({ focusedVault: vault }));
    expect(plan.lod).toBe(2);
    expect(plan.titles.length).toBeGreaterThan(8);
    expect(plan.edges.length).toBeGreaterThan(0);
    expect(plan.edges.every((e) => e.from.note.vault === vault && e.kind !== 'citation')).toBe(
      true,
    );
    // Titles never overlap each other.
    for (const a of plan.titles) {
      for (const b of plan.titles) {
        if (a === b) continue;
        const apart =
          Math.abs(a.label.x - b.label.x) * 2 >= a.label.width + b.label.width ||
          Math.abs(a.label.y - b.label.y) * 2 >= a.label.height + b.label.height;
        expect(apart).toBe(true);
      }
    }
  });

  it('adds glyphs on every visible note and line marks for the selection above 1.20', () => {
    const { scene } = sceneOf(1000);
    const key = [...scene.notes.values()].find((n) => n.note.cites && n.note.anchored)?.key;
    if (!key) throw new Error('no note with both glyphs');
    const plan = planFrame(scene, at(scene, 1.5, key), viewport, state({ selected: key }));
    expect(plan.lod).toBe(3);
    expect(plan.lineMarks?.key).toBe(key);
    const marked = plan.discs.filter((n) => n.note.cites || n.note.anchored);
    expect(plan.glyphs).toEqual(marked);
  });

  it('plans a frame of 1,000 notes well inside a 16.7ms frame', () => {
    const { scene } = sceneOf(1200);
    const island = scene.world.byId.get('team/payments') as Island;
    const camera = { x: island.cx, y: island.cy, zoom: 0.9 };
    const s = state({ focusedVault: 'team/payments' });
    planFrame(scene, camera, viewport, s);
    const start = performance.now();
    for (let i = 0; i < 20; i++) planFrame(scene, { ...camera, x: camera.x + i * 7 }, viewport, s);
    const each = (performance.now() - start) / 20;
    // jsdom is slower than a browser; the browser measurement is in the PR.
    expect(each).toBeLessThan(16.7);
  });

  it('hides the later of two overlapping vault names unless its vault is focused', () => {
    const world = buildWorld(
      [
        { id: 'team/a-very-long-vault-name', notes: 1 },
        { id: 'team/b-another-long-vault-name', notes: 1 },
      ],
      [],
    );
    const scene = buildScene(world, []);
    const camera = { ...fitBounds(world.bounds, viewport), zoom: 0.15 };
    const plan = planFrame(scene, camera, viewport, state());
    expect(plan.islands.map((i) => i.label !== null)).toEqual([true, false]);
    const focused = planFrame(
      scene,
      camera,
      viewport,
      state({ focusedVault: 'team/b-another-long-vault-name' }),
    );
    expect(focused.islands[1]?.label).not.toBeNull();
    // And the earlier name gives way to it: the two are never drawn over each other.
    expect(focused.islands[0]?.label).toBeNull();
  });

  it('names the hovered vault before the focused one, never the two over each other', () => {
    const ids = ['team/a-very-long-vault-name', 'team/b-another-long-vault-name'] as const;
    const fixture = makeFixtureWorld(ids, 6);
    const world = buildWorld(
      fixture.vaults.map((v) => ({ id: v.id, notes: v.notes.length })),
      [],
    );
    const scene = buildScene(world, loadedFrom(fixture));
    const camera = { ...fitBounds(world.bounds, viewport), zoom: 0.15 };
    const noteIn = (vault: string) => {
      const found = [...scene.notes].find(([, placed]) => placed.note.vault === vault);
      if (!found) throw new Error(`no note in ${vault}`);
      return found[0];
    };
    const named = (patch: Partial<FrameState>) =>
      planFrame(scene, camera, viewport, state(patch)).islands.map((i) => i.label !== null);
    // The two names overlap here: with neither vault preferred the later one hides.
    expect(named({})).toEqual([true, false]);
    expect(named({ hovered: noteIn(ids[1]) })).toEqual([false, true]);
    expect(named({ focusedVault: ids[0], hovered: noteIn(ids[1]) })).toEqual([false, true]);
    expect(named({ focusedVault: ids[1], hovered: noteIn(ids[0]) })).toEqual([true, false]);
    expect(named({ focusedVault: ids[1], hovered: noteIn(ids[1]) })).toEqual([false, true]);
  });

  it('draws no two vault names over each other on a phone, whichever vault is focused', () => {
    // The demo's five vaults: at 390px the long name on the left reached into `org`,
    // which the engine takes as focused at the fit, being under the middle of the canvas.
    const world = buildWorld(
      [
        { id: 'agent/amara-assistant', notes: 0 },
        { id: 'agent/triage-bot', notes: 1 },
        { id: 'org', notes: 5 },
        { id: 'person/amara', notes: 1 },
        { id: 'team/platform', notes: 3 },
      ],
      [],
    );
    const scene = buildScene(world, []);
    const phone = { width: 358, height: 492 };
    const camera = fitBounds(world.bounds, phone);
    const apart = (a: Label, b: Label) =>
      Math.abs(a.x - b.x) * 2 >= a.width + b.width ||
      Math.abs(a.y - b.y) * 2 >= a.height + b.height;
    for (const focusedVault of [null, ...world.islands.map((i) => i.id)]) {
      const plan = planFrame(scene, camera, phone, state({ focusedVault }));
      const names = plan.islands.flatMap((i) => (i.label ? [i.label] : []));
      if (focusedVault) expect(names.map((l) => l.text)).toContain(focusedVault);
      for (const a of names) {
        for (const b of names) {
          if (a !== b) expect([a.text, b.text, apart(a, b)]).toEqual([a.text, b.text, true]);
        }
        // Whole inside the canvas: every island's centre is in view at the fit.
        expect([a.text, a.x - a.width / 2 >= 0, a.x + a.width / 2 <= phone.width]).toEqual([
          a.text,
          true,
          true,
        ]);
      }
    }
  });

  it('moves a name in from the side of the canvas, and lets it leave with its island', () => {
    // 100 wide on a canvas of 400: whole between 54 and 346.
    expect(keptInside(200, 100, 400)).toBe(200);
    expect(keptInside(20, 100, 400)).toBe(54);
    expect(keptInside(390, 100, 400)).toBe(346);
    // Its island's centre has left the canvas: the name follows, still on that point.
    expect(keptInside(-10, 100, 400)).toBe(40);
    expect(keptInside(430, 100, 400)).toBe(380);
    expect(keptInside(-200, 100, 400)).toBe(-150);
    // No jump where the two rules meet.
    expect(keptInside(4, 100, 400)).toBe(54);
    expect(keptInside(3, 100, 400)).toBe(53);
    // Too wide to keep 4px of sea on both sides: it stays centred on its island.
    expect(keptInside(20, 500, 400)).toBe(20);
    expect(keptInside(20, 393, 400)).toBe(20);
    expect(keptInside(20, 392, 400)).toBe(200);
  });

  it('names a vault at the side of the canvas in full', () => {
    const world = buildWorld([{ id: 'team/a-very-long-vault-name', notes: 1 }], []);
    const scene = buildScene(world, []);
    const island = world.islands[0];
    if (!island) throw new Error('no island');
    // The island's centre 10px inside the left side of the canvas.
    const camera = { x: island.cx + (viewport.width / 2 - 10) / 0.3, y: island.cy, zoom: 0.3 };
    const label = planFrame(scene, camera, viewport, state()).islands[0]?.label;
    if (!label) throw new Error('no name');
    expect(label.x - label.width / 2).toBeGreaterThanOrEqual(0);
    expect(label.x - label.width / 2).toBeLessThanOrEqual(10);
  });
});

describe('the scene', () => {
  it('drops an edge whose other end is in a vault outside reach', () => {
    const fixture = makeFixtureWorld(['eng'], 30);
    const world = buildWorld([{ id: 'eng', notes: 30 }], []);
    const from = fixture.vaults[0]?.notes.find((n) => n.lines > 0);
    if (!from) throw new Error('no note');
    const loaded = loadedFrom(fixture).map((v) => ({
      ...v,
      edges: [
        {
          kind: 'relation' as const,
          name: 'depends_on',
          from: { vault: 'eng', note: from.path },
          to: { vault: 'secret', note: 'plans.md' },
        },
        {
          kind: 'anchor' as const,
          from: { vault: 'eng', note: from.path },
          to: { repo: 'nowhere' },
        },
      ],
    }));
    const scene = buildScene(world, loaded);
    expect(scene.edges).toEqual([]);
    expect([...scene.notes.keys()].some((k) => k.startsWith('secret'))).toBe(false);
  });

  it('never places a vault the overview did not list', () => {
    const fixture = makeFixtureWorld(['eng', 'secret'], 40);
    const world = buildWorld([{ id: 'eng', notes: 20 }], []);
    const scene = buildScene(world, loadedFrom(fixture));
    expect(scene.vaults.has('secret')).toBe(false);
    expect([...scene.notes.values()].every((n) => n.note.vault === 'eng')).toBe(true);
  });

  it('gives every disc a hit area of at least 24 by 24 pixels', () => {
    const world = buildWorld([{ id: 'eng', notes: 1 }], []);
    const note = {
      vault: 'eng',
      path: 'one.md',
      title: 'One',
      lines: 1,
      valid_lines: 1,
      cites: false,
      anchored: false,
      prov: { stated: 1, inferred: 0, hunch: 0, none: 0 },
      kinds: { human: 1, ai: 0 },
      categories: [],
      drifted: 0,
      superseded: 0,
    };
    const scene = buildScene(world, [
      { id: 'eng', folders: [{ path: '', notes: [note] }], sources: [], edges: [] },
    ]);
    const small = scene.notes.get(noteKey('eng', 'one.md'));
    if (!small) throw new Error('not placed');
    expect(small.r).toBe(8);
    const zoom = 0.5;
    // 11 screen pixels off centre: outside the drawn disc (4px), inside the 12px target.
    expect(hitNote(scene, small.x + 11 / zoom, small.y, 12 / zoom)?.key).toBe(small.key);
    expect(hitNote(scene, small.x, small.y - 11 / zoom, 12 / zoom)?.key).toBe(small.key);
    expect(hitNote(scene, small.x + 13 / zoom, small.y, 12 / zoom)).toBeNull();
  });

  it('shows a relation on a past date only when both notes have a line valid then', () => {
    const { scene } = sceneOf(200);
    const edge = scene.edges.find((e) => e.kind === 'relation' && e.toNote);
    if (!edge?.toNote) throw new Error('no relation');
    expect(edgeValidOn(edge, null)).toBe(true);
    const gone = {
      ...edge,
      toNote: { ...edge.toNote, note: { ...edge.toNote.note, valid_lines: 0 } },
    };
    expect(edgeValidOn(gone, '2025-01-01')).toBe(false);
    expect(edgeValidOn(gone, null)).toBe(true);
  });

  it('filters hide notes by vault, provenance, author kind, category, drift and supersession', () => {
    const { scene } = sceneOf(300);
    const notes = [...scene.notes.values()];
    const count = (f: Partial<typeof NO_FILTERS>) =>
      notes.filter((n) => passes({ ...NO_FILTERS, ...f }, n, null)).length;
    expect(count({})).toBe(notes.length);
    expect(count({ hiddenVaults: new Set(['org']) })).toBe(
      notes.filter((n) => n.note.vault !== 'org').length,
    );
    expect(count({ prov: new Set(['hunch'] as const) })).toBe(
      notes.filter((n) => n.note.prov.hunch > 0).length,
    );
    expect(count({ kinds: new Set(['human'] as const) })).toBe(
      notes.filter((n) => n.note.kinds.human > 0).length,
    );
    expect(count({ categories: new Set(['risk']) })).toBe(
      notes.filter((n) => n.note.categories.includes('risk')).length,
    );
    expect(count({ drifted: true })).toBe(notes.filter((n) => n.note.drifted > 0).length);
    expect(count({ superseded: true })).toBe(notes.filter((n) => n.note.superseded > 0).length);
    // Filters never move a note.
    const before = notes.map((n) => [n.x, n.y]);
    count({ drifted: true });
    expect(notes.map((n) => [n.x, n.y])).toEqual(before);
  });

  it('finds the neighbourhood: the note, its folder, and notes one edge away', () => {
    const { scene } = sceneOf(300);
    const edge = scene.edges.find(
      (e) => e.kind === 'relation' && e.toNote && e.toNote.folder !== e.from.folder,
    );
    if (!edge?.toNote) throw new Error('no cross-folder relation');
    const set = neighbourhood(scene, edge.from.key);
    expect(set.has(edge.from.key)).toBe(true);
    expect(set.has(edge.toNote.key)).toBe(true);
    const folder = scene.vaults
      .get(edge.from.note.vault)
      ?.folders.find((f) => f.path === edge.from.folder);
    for (const n of folder?.notes ?? []) expect(set.has(n.key)).toBe(true);
    expect(relationsOf(scene, edge.from.key).map((r) => r.text)).toContain(
      `${edge.name ?? ''} ${edge.toNote.note.title}`,
    );
  });
});

const PALETTE: Palette = {
  sea: '#d7e3e8',
  land: '#f7f1e4',
  ground: '#f8f8f8',
  coast: '#3d5c68',
  vault: { org: '#3d5163', team: '#0f5f56', person: '#6b3d8f', agent: '#1e4f86' },
  fg: '#12141a',
  fgMuted: '#3f4754',
  fgSubtle: '#545c6a',
  surface: '#ffffff',
  line: '#d5dae3',
  accent: '#4338ca',
  focus: '#4338ca',
  edge: {
    relation: '#3d5163',
    citation: '#6b5428',
    anchor: '#0c6a45',
    evidence: '#5b21b6',
    supersedes: '#8a4f00',
  },
  prov: { stated: '#0c6a45', inferred: '#8a4f00', hunch: '#86198f' },
  firing: '#0b6e7a',
  driftChanged: '#8a4f00',
  danger: '#b4233a',
  font: 'system-ui',
};

describe('a painted frame', () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  function paint(scene: Scene, camera: Camera, s: FrameState, palette: Palette = PALETTE) {
    withPath2D();
    const recorded = recordingContext();
    drawFrame(recorded.ctx, {
      plan: planFrame(scene, camera, viewport, s),
      camera,
      viewport,
      dpr: 1,
      palette,
      selected: s.selected,
      hovered: null,
      treeFocus: null,
      neighbourhood: s.neighbourhood,
      asOf: s.asOf,
      lineMarks: null,
      pulses: [],
      counts: new Map(scene.world.islands.map((i) => [i.id, i.count])),
      kinds: new Map(scene.world.islands.map((i) => [i.id, i.kind])),
    });
    return recorded;
  }

  it('names each island and its note count in the fit view, and draws no discs', () => {
    const { scene } = sceneOf(1000);
    const recorded = paint(scene, fitBounds(scene.world.bounds, viewport), state());
    for (const id of VAULTS) expect(recorded.texts()).toContain(id);
    expect(recorded.texts().some((t) => /^\d[\d,]* notes$/.test(t))).toBe(true);
    expect(recorded.arcs()).toBe(0);
  });

  it('writes each vault in the colour of its dot in the tree, and draws notes in the ink', () => {
    const { scene } = sceneOf(1000);
    const names = paint(scene, fitBounds(scene.world.bounds, viewport), state());
    const inkOf = (text: string) =>
      names.calls.find((c) => c.name === 'fillText' && c.args[0] === text)?.fill;
    expect(VAULTS.map(inkOf)).toEqual(
      (['org', 'team', 'team', 'person', 'agent'] as const).map((kind) => PALETTE.vault[kind]),
    );
    // One that the filter hides is still named, in the muted ink and not see-through.
    const filters = { ...NO_FILTERS, hiddenVaults: new Set(['org']) };
    const camera = fitBounds(scene.world.bounds, viewport);
    const hidden = paint(scene, camera, state({ filters })).calls.find(
      (c) => c.name === 'fillText' && c.args[0] === 'org',
    );
    expect([hidden?.fill, hidden?.alpha]).toEqual([PALETTE.fgMuted, 1]);
    const island = scene.world.byId.get('person/ada') as Island;
    const notes = paint(scene, { x: island.cx, y: island.cy, zoom: 1 }, state());
    const discs = notes.calls.filter(
      (c) => c.name === 'fill' && c.args[0] instanceof RecordingPath && c.args[0].count('arc') > 0,
    );
    expect(discs.map((c) => c.fill)).toContain(PALETTE.fg);
    for (const kind of ['org', 'team', 'person', 'agent'] as const)
      expect(discs.map((c) => c.fill)).not.toContain(PALETTE.vault[kind]);
  });

  it('names a folder that the filter hides in the muted ink, and not see-through', () => {
    const [org] = loadedFrom(makeFixtureWorld(['org'], 300));
    if (!org) throw new Error('no vault');
    const folders = org.folders.map((f) => ({ path: f.path, notes: f.notes.length }));
    const scene = buildScene(layoutGroups([{ id: 'org', notes: 300 }], 'org', folders, []), [org]);
    const camera = fitBounds(scene.world.bounds, viewport);
    const [shown, ...others] = folders.map((f) => f.path).filter(Boolean);
    const filters = { ...NO_FILTERS, folder: shown ?? null };
    const names = paint(scene, camera, state({ filters })).calls.filter(
      (c) => c.name === 'fillText' && folders.some((f) => f.path === c.args[0]),
    );
    const drawn = new Map(names.map((c) => [c.args[0], [c.fill, c.alpha]]));
    expect(drawn.get(shown)).toEqual([PALETTE.fg, 1]);
    expect(others.length).toBeGreaterThan(0);
    for (const path of others)
      expect([path, drawn.get(path)]).toEqual([path, [PALETTE.fgMuted, 1]]);
  });

  it('draws one disc per visible note when zoomed in', () => {
    const { scene } = sceneOf(1000);
    const island = scene.world.byId.get('org') as Island;
    const camera = { x: island.cx, y: island.cy, zoom: 0.5 };
    const s = state();
    const plan = planFrame(scene, camera, viewport, s);
    const recorded = paint(scene, camera, s);
    // Each disc is one arc, filled and stroked once each (solid) or (hollow).
    expect(recorded.arcs()).toBeGreaterThanOrEqual(plan.discs.length * 2);
    expect(plan.discs.length).toBeGreaterThan(0);
  });

  it('dims everything outside the neighbourhood', () => {
    const { scene } = sceneOf(300);
    const key = noteKey(
      'org',
      [...scene.notes.values()].find((n) => n.note.vault === 'org')?.note.path ?? '',
    );
    const set = neighbourhood(scene, key);
    const recorded = paint(
      scene,
      at(scene, 0.6, key),
      state({ selected: key, neighbourhood: set }),
    );
    // Each disc's alpha, from the arc at its centre in the paths filled.
    const alphaAt = new Map<string, number>();
    for (const call of recorded.calls) {
      if (call.name !== 'fill' || !(call.args[0] instanceof RecordingPath)) continue;
      for (const op of call.args[0].ops) {
        if (op.op === 'arc') alphaAt.set(`${String(op.args[0])},${String(op.args[1])}`, call.alpha);
      }
    }
    const plan = planFrame(
      scene,
      at(scene, 0.6, key),
      viewport,
      state({ selected: key, neighbourhood: set }),
    );
    const inside = plan.discs.filter((n) => set.has(n.key));
    const outside = plan.discs.filter((n) => !set.has(n.key));
    expect(inside.length).toBeGreaterThan(0);
    expect(outside.length).toBeGreaterThan(0);
    const alpha = (n: { x: number; y: number }) => alphaAt.get(`${String(n.x)},${String(n.y)}`);
    expect(inside.every((n) => alpha(n) === 1)).toBe(true);
    expect(outside.every((n) => (alpha(n) ?? 1) < 0.5)).toBe(true);
    expect(recorded.ctx.globalAlpha).toBe(1);
  });

  it('scales canvas label fonts and boxes when the root font size grows (issue 1552)', () => {
    const { scene } = sceneOf(1000);
    const fit = fitBounds(scene.world.bounds, viewport);
    const scaled = paint(scene, fit, state({ textScale: 1.5 }), { ...PALETTE, textScale: 1.5 });
    const vaultFont = scaled.calls.find((c) => c.name === 'fillText' && c.args[0] === 'org')?.font;
    const countFont = scaled.calls.find(
      (c) => c.name === 'fillText' && /^\d[\d,]* notes$/.test(String(c.args[0])),
    )?.font;
    expect(vaultFont).toBe('600 22.5px system-ui');
    expect(countFont).toBe('500 18px system-ui');
    const island = scene.world.byId.get('org') as Island;
    const zoomed = planFrame(
      scene,
      { x: island.cx, y: island.cy, zoom: 1 },
      viewport,
      state({ textScale: 1.5 }),
    );
    expect(zoomed.titles.length).toBeGreaterThanOrEqual(5);
    expect(zoomed.titles.every((t) => t.label.height === 24)).toBe(true);
    const labels: Label[] = [
      ...zoomed.islands.flatMap((i) => (i.label ? [i.label] : [])),
      ...zoomed.folders.flatMap((f) => (f.label ? [f.label] : [])),
      ...zoomed.reefs.flatMap((r) => (r.label ? [r.label] : [])),
      ...zoomed.sources.flatMap((s) => (s.label ? [s.label] : [])),
      ...zoomed.titles.map((t) => t.label),
    ];
    expect(labels.length).toBeGreaterThanOrEqual(zoomed.titles.length);
    for (let i = 0; i < labels.length; i++) {
      for (let j = i + 1; j < labels.length; j++) {
        const a = labels[i];
        const b = labels[j];
        if (!a || !b) continue;
        const collides =
          Math.abs(a.x - b.x) * 2 < a.width + b.width + 8 &&
          Math.abs(a.y - b.y) * 2 < a.height + b.height + 2;
        expect(collides).toBe(false);
      }
    }
  });

  it('reserves scaled LOD 0 vault count pills with live counts so they do not cover neighboring vault names', () => {
    const world = buildWorld(
      [
        { id: 'org', notes: 20 },
        { id: 'team/a', notes: 20 },
      ],
      [],
    );
    const [first, second] = world.islands;
    if (!first || !second) throw new Error('two islands');
    // Vertical case: centers 48px apart vertically at zoom 0.25.
    const vertical = buildScene(
      {
        ...world,
        islands: [
          { ...first, cx: 0, cy: 0, r: 40 },
          { ...second, cx: 0, cy: 192, r: 40 },
        ],
      },
      [],
    );
    const vPlan = planFrame(
      vertical,
      { x: 0, y: 96, zoom: 0.25 },
      viewport,
      state({ textScale: 1.5 }),
    );
    expect(vPlan.lod).toBe(0);
    expect(vPlan.islands.map((i) => i.label !== null)).toEqual([true, false]);

    // Horizontal case with differing overview (1) vs live renderer count (1,234,567).
    const horizontal = buildScene(
      {
        ...world,
        islands: [
          { ...first, cx: 0, cy: 0, r: 40, count: 1 },
          { ...second, cx: 368, cy: 0, r: 40, count: 1 },
        ],
      },
      [],
    );
    const counts = new Map([
      ['org', 1_234_567],
      ['team/a', 1],
    ]);
    const hPlan = planFrame(
      horizontal,
      { x: 184, y: 0, zoom: 0.25 },
      viewport,
      state({ counts, textScale: 1.5 }),
    );
    expect(hPlan.lod).toBe(0);
    expect(hPlan.islands.map((i) => i.label !== null)).toEqual([true, false]);
    const pill = hPlan.islands[0]?.pill;
    expect(pill).not.toBeNull();
    withPath2D();
    const recorded = recordingContext();
    drawFrame(recorded.ctx, {
      plan: hPlan,
      camera: { x: 184, y: 0, zoom: 0.25 },
      viewport,
      dpr: 1,
      palette: { ...PALETTE, textScale: 1.5 },
      selected: null,
      hovered: null,
      treeFocus: null,
      neighbourhood: null,
      asOf: null,
      lineMarks: null,
      pulses: [],
      counts,
      kinds: new Map(horizontal.world.islands.map((i) => [i.id, i.kind])),
    });
    const rectCall = recorded.calls.find((c) => c.name === 'roundRect');
    expect(rectCall).toBeDefined();
    expect(Number(rectCall?.args[2])).toBeLessThanOrEqual(pill?.width ?? 0);
  });

  it('bounds long scaled vault names and LOD 0 pills inside a narrow canvas at 24px root', () => {
    const world = buildWorld([{ id: 'team/a-very-long-vault-name', notes: 10 }], []);
    const [island] = world.islands;
    if (!island) throw new Error('one island');
    const narrow = { width: 320, height: 480 };
    // Place island center 10px from the left edge at zoom 0.25.
    const scene = buildScene({ ...world, islands: [{ ...island, cx: 0, cy: 0, r: 40 }] }, []);
    const plan = planFrame(scene, { x: 600, y: 0, zoom: 0.25 }, narrow, state({ textScale: 1.5 }));
    expect(plan.islands).toHaveLength(1);
    const label = plan.islands[0]?.label;
    const pill = plan.islands[0]?.pill;
    expect(label).toBeDefined();
    expect(label).not.toBeNull();
    expect(pill).toBeDefined();
    expect(pill).not.toBeNull();
    if (!label || !pill) throw new Error('expected island label and pill');
    expect(label.width).toBeLessThanOrEqual(narrow.width - 8);
    expect(label.x - label.width / 2).toBeGreaterThanOrEqual(0);
    expect(label.x + label.width / 2).toBeLessThanOrEqual(narrow.width);
    expect(pill.x - pill.width / 2).toBeGreaterThanOrEqual(0);
    expect(pill.x + pill.width / 2).toBeLessThanOrEqual(narrow.width);

    // Near bottom edge (island center at screen y=453 on 320x480 at zoom 0.25): name and pill stay inside vertically.
    const bottomPlan = planFrame(
      scene,
      { x: 0, y: -(453 - narrow.height / 2) / 0.25, zoom: 0.25 },
      narrow,
      state({ textScale: 1.5 }),
    );
    expect(bottomPlan.islands).toHaveLength(1);
    const bLabel = bottomPlan.islands[0]?.label;
    const bPill = bottomPlan.islands[0]?.pill;
    expect(bLabel).toBeDefined();
    expect(bLabel).not.toBeNull();
    expect(bPill).toBeDefined();
    expect(bPill).not.toBeNull();
    if (!bLabel || !bPill) throw new Error('expected bottom island label and pill');
    expect(bLabel.y - bLabel.height / 2).toBeGreaterThanOrEqual(4);
    expect(bPill.y + bPill.height / 2).toBeLessThanOrEqual(narrow.height - 4);
    expect(overlaps(bLabel, bPill)).toBe(false);
  });

  it('caps forced selected/hovered titles across narrow, Unicode, numeric, simultaneous, and all four edges', () => {
    const [org] = loadedFrom(makeFixtureWorld(['org'], 40));
    if (!org) throw new Error('no vault');
    const folder = org.folders[0];
    const target = folder?.notes[0];
    if (!folder || !target) throw new Error('no note');
    const cases = [
      { title: 'W'.repeat(32), expectTruncated: true },
      { title: 'W'.repeat(20) + '🚀abc', expectTruncated: true },
      { title: 'i'.repeat(27) + '🚀abc', expectTruncated: false },
      { title: '1'.repeat(20), expectTruncated: false },
    ] as const;
    const narrow = { width: 320, height: 480 };
    for (const { title, expectTruncated } of cases) {
      const modified: LoadedVault = {
        ...org,
        folders: org.folders.map((f, fi) =>
          fi === 0 ? { ...f, notes: f.notes.map((n, ni) => (ni === 0 ? { ...n, title } : n)) } : f,
        ),
      };
      const folders = modified.folders.map((f) => ({ path: f.path, notes: f.notes.length }));
      const scene = buildScene(layoutGroups([{ id: 'org', notes: 40 }], 'org', folders, []), [
        modified,
      ]);
      const key = noteKey('org', target.path);
      const placed = scene.notes.get(key);
      if (!placed) throw new Error('missing placed note');
      for (const patch of [{ selected: key }, { hovered: key }] as const) {
        const plan = planFrame(
          scene,
          { x: placed.x, y: placed.y, zoom: 1 },
          narrow,
          state({ ...patch, repoName: (id) => id, textScale: 1.5 }),
        );
        const entry = plan.titles.find((t) => t.note.key === key);
        expect(entry).toBeDefined();
        if (!entry) continue;
        expect(entry.label.width).toBeLessThanOrEqual(narrow.width - 8);
        expect(entry.label.x - entry.label.width / 2).toBeGreaterThanOrEqual(0);
        expect(entry.label.x + entry.label.width / 2).toBeLessThanOrEqual(narrow.width);
        // Never split a surrogate pair (encodeURIComponent throws URIError on lone surrogates).
        expect(() => encodeURIComponent(entry.label.text)).not.toThrow();
        expect(entry.label.text.endsWith('…')).toBe(expectTruncated);
        if (title === '1'.repeat(20)) {
          // Numeric titles keep full digit width and are not compressed as narrow glyphs.
          expect(entry.label.width).toBeGreaterThanOrEqual(Math.ceil(20 * 6.9 * 1.5));
        }
      }
    }

    // Group name retry never discards truncation past the viewport width at 24px root.
    const longGroupName = 'A'.repeat(30);
    const baseGroupWorld = layoutGroups(
      [{ id: 'org', notes: 40 }],
      'org',
      [{ path: longGroupName, notes: 40 }],
      [],
    );
    const g0 = baseGroupWorld.groups?.[0];
    if (!g0) throw new Error('expected group');
    const customGroupScene = buildScene(
      {
        ...baseGroupWorld,
        groups: [{ ...g0, name: longGroupName, cx: 0, cy: 0, r: 100 }],
      },
      [org],
    );
    const groupPlan = planFrame(
      customGroupScene,
      { x: 0, y: 0, zoom: 1 },
      narrow,
      state({ textScale: 1.5 }),
    );
    const gName = groupPlan.groups[0]?.name;
    expect(gName).toBeDefined();
    expect(gName).not.toBeNull();
    if (!gName) throw new Error('expected group name');
    expect(gName.width).toBeLessThanOrEqual(narrow.width - 8);
    expect(gName.x - gName.width / 2).toBeGreaterThanOrEqual(4);
    expect(gName.x + gName.width / 2).toBeLessThanOrEqual(narrow.width - 4);

    // Ungrouped multi-vault map: forced selected title stays inside all four viewport edges,
    // and simultaneous selection + hover near the bottom edge do not paint over each other.
    const { scene: multi } = sceneOf(200);
    const orgNotes = [...multi.notes.values()].filter((n) => n.note.vault === 'org');
    const sample = orgNotes[0];
    const second = orgNotes[1];
    if (!sample || !second) throw new Error('no org notes');
    const edgeCameras = [
      { x: sample.x, y: sample.y - 213, zoom: 1 },
      { x: sample.x, y: sample.y + 230, zoom: 1 },
      { x: sample.x + 150, y: sample.y, zoom: 1 },
      { x: sample.x - 150, y: sample.y, zoom: 1 },
    ];
    for (const camera of edgeCameras) {
      const plan = planFrame(
        multi,
        camera,
        narrow,
        state({ selected: sample.key, textScale: 1.5 }),
      );
      const entry = plan.titles.find((t) => t.note.key === sample.key);
      expect(entry).toBeDefined();
      if (!entry) continue;
      expect(entry.label.x - entry.label.width / 2).toBeGreaterThanOrEqual(0);
      expect(entry.label.x + entry.label.width / 2).toBeLessThanOrEqual(narrow.width);
      expect(entry.label.y - entry.label.height / 2).toBeGreaterThanOrEqual(0);
      expect(entry.label.y + entry.label.height / 2).toBeLessThanOrEqual(narrow.height);
    }

    // Simultaneous selected at screen (160, 445) and hovered at screen (160, 470),
    // with a folder label blocking (160, 418) so the first two upward retries collide.
    const pairSample = { ...sample, r: 8 };
    const pairSecond = { ...second, x: sample.x, y: sample.y + 25, r: 8 };
    const pairVault = multi.vaults.get('org');
    if (!pairVault) throw new Error('expected org vault');
    const pairScene: Scene = {
      ...multi,
      notes: new Map([...multi.notes, [sample.key, pairSample], [second.key, pairSecond]]),
      vaults: new Map([
        ...multi.vaults,
        [
          'org',
          {
            ...pairVault,
            folders: pairVault.folders.map((f, fi) => ({
              ...f,
              ...(fi === 0
                ? {
                    path: 'blocker',
                    cx: sample.x,
                    cy: sample.y - 27,
                    labelX: sample.x,
                    labelY: sample.y - 27,
                  }
                : {}),
              notes: f.notes.map((n) =>
                n.key === sample.key ? pairSample : n.key === second.key ? pairSecond : n,
              ),
            })),
          },
        ],
      ]),
    };
    const pairPlan = planFrame(
      pairScene,
      { x: sample.x, y: sample.y - 205, zoom: 1 },
      narrow,
      state({ selected: sample.key, hovered: second.key, textScale: 1.5 }),
    );
    const selTitle = pairPlan.titles.find((t) => t.note.key === sample.key);
    const hovTitle = pairPlan.titles.find((t) => t.note.key === second.key);
    const blockerFolder = pairPlan.folders.find((f) => f.label?.text === 'BLOCKER')?.label;
    expect(selTitle).toBeDefined();
    expect(hovTitle).toBeDefined();
    expect(blockerFolder).toBeDefined();
    if (!selTitle || !hovTitle || !blockerFolder)
      throw new Error('expected forced titles and blocking folder label');
    expect(overlaps(selTitle.label, hovTitle.label)).toBe(false);
    expect(overlaps(hovTitle.label, blockerFolder)).toBe(false);
    expect(selTitle.label.y + selTitle.label.height / 2).toBeLessThanOrEqual(narrow.height);
    expect(hovTitle.label.y + hovTitle.label.height / 2).toBeLessThanOrEqual(narrow.height);

    // Repository and folder labels stay horizontally bounded inside a 320px canvas at 24px root.
    const longRepo = 'W'.repeat(32);
    const reefWorld = buildWorld([{ id: 'org', notes: 5 }], [longRepo]);
    const r0 = reefWorld.reefs[0];
    const i0 = reefWorld.islands[0];
    if (!r0 || !i0) throw new Error('expected reef and island');
    const longFolderScene = buildScene(
      {
        ...reefWorld,
        islands: [{ ...i0, cx: 0, cy: 0, r: 120 }],
        reefs: [{ ...r0, x: 0, y: 180, r: 20 }],
      },
      [
        {
          ...org,
          folders: [
            {
              path: 'folder/' + 'W'.repeat(30),
              notes: [{ ...sample.note, path: 'folder/n.md', title: 'Note' }],
            },
          ],
          edges: [],
          sources: [],
        },
      ],
    );
    const rfPlan = planFrame(
      longFolderScene,
      { x: 0, y: 0, zoom: 0.7 },
      narrow,
      state({ repo: longRepo, textScale: 1.5 }),
    );
    const repoLabel = rfPlan.reefs[0]?.label;
    expect(repoLabel).toBeDefined();
    expect(repoLabel).not.toBeNull();
    if (!repoLabel) throw new Error('expected repo label');
    expect(repoLabel.x - repoLabel.width / 2).toBeGreaterThanOrEqual(4);
    expect(repoLabel.x + repoLabel.width / 2).toBeLessThanOrEqual(narrow.width - 4);
    const folderLabel = rfPlan.folders.find((f) => f.label !== null)?.label;
    expect(folderLabel).toBeDefined();
    if (!folderLabel) throw new Error('expected folder label');
    expect(folderLabel.x - folderLabel.width / 2).toBeGreaterThanOrEqual(4);
    expect(folderLabel.x + folderLabel.width / 2).toBeLessThanOrEqual(narrow.width - 4);
  });

  it('keeps outside-view pills clear of selected titles, group labels, and growth pills, and preserves wide-screen titles', () => {
    const [org] = loadedFrom(makeFixtureWorld(['org'], 40));
    if (!org) throw new Error('no vault');
    const folder = org.folders[0];
    const target = folder?.notes[0];
    if (!folder || !target) throw new Error('no note');
    const sourceTitle = 'S'.repeat(40);
    const modified: LoadedVault = {
      ...org,
      folders: org.folders.map((f, fi) =>
        fi === 0
          ? {
              ...f,
              notes: f.notes.map((n, ni) => (ni === 0 ? { ...n, title: 'Plan' } : n)),
            }
          : f,
      ),
      sources: [...org.sources, { path: 'sources/far.md', title: sourceTitle }],
      edges: [
        ...org.edges,
        {
          from: { vault: 'org', note: target.path },
          to: { vault: 'org', note: 'sources/far.md' },
          kind: 'citation',
        },
      ],
    };
    const folders = modified.folders.map((f) => ({ path: f.path, notes: f.notes.length }));
    const scene = buildScene(layoutGroups([{ id: 'org', notes: 40 }], 'org', folders, []), [
      modified,
    ]);
    const key = noteKey('org', target.path);
    const note = scene.notes.get(key);
    if (!note) throw new Error('missing note');
    // Place the selected note at screen (80, 12) on 320x480 so its source shelf is offscreen.
    const narrow = { width: 320, height: 480 };
    const camera = { x: note.x + 80 / 1.5, y: note.y + 228 / 1.5, zoom: 1.5 };
    const plan = planFrame(
      scene,
      camera,
      narrow,
      state({ selected: key, repoName: (id) => id, textScale: 1.5 }),
    );
    expect(plan.outside).toBeDefined();
    expect(plan.outside?.sources).toBeGreaterThanOrEqual(1);
    const box = outsideBounds(narrow.width, 1.5, plan.outside);
    const entry = plan.titles.find((t) => t.note.key === key);
    expect(entry).toBeDefined();
    if (!entry) throw new Error('expected selected title');
    const hits = (l: Label) =>
      l.x + l.width / 2 > box.x &&
      l.x - l.width / 2 < box.x + box.width &&
      l.y + l.height / 2 > box.y &&
      l.y - l.height / 2 < box.y + box.height;
    expect(hits(entry.label)).toBe(false);
    // No surviving group label overlaps the outside-view notification either, including
    // an open group whose header initially lands at (80, 30) inside y=10..51.
    for (const g of plan.groups) {
      if (g.name) expect(hits(g.name)).toBe(false);
      if (g.count) expect(hits(g.count)).toBe(false);
    }
    const baseGroup = scene.world.groups?.[0];
    if (!baseGroup) throw new Error('expected group');
    const openGroupScene: Scene = {
      ...scene,
      world: {
        ...scene.world,
        groups: [{ ...baseGroup, cx: note.x, cy: note.y + 118 / 1.5, r: 100 / 1.5 }],
      },
    };
    const openGroupPlan = planFrame(
      openGroupScene,
      camera,
      narrow,
      state({ selected: key, openGroup: baseGroup.path, repoName: (id) => id, textScale: 1.5 }),
    );
    expect(openGroupPlan.outside).toBeDefined();
    for (const g of openGroupPlan.groups) {
      if (g.name) expect(hits(g.name)).toBe(false);
      if (g.count) expect(hits(g.count)).toBe(false);
    }

    // Live growth pill uses the shared offset below outsideBounds AND planFrame reserves it
    // so forced selected titles sit clear of BOTH outside-view and growth pills.
    const growthPlan = planFrame(
      scene,
      camera,
      narrow,
      state({ selected: key, repoName: (id) => id, hasGrowth: true, textScale: 1.5 }),
    );
    const growthTitle = growthPlan.titles.find((t) => t.note.key === key);
    expect(growthTitle).toBeDefined();
    if (!growthTitle) throw new Error('expected selected title under growth');
    withPath2D();
    const growthRec = recordingContext();
    drawGrowth(
      growthRec.ctx,
      { notes: [note], edges: [], start: 0, author: 'alice' },
      camera,
      narrow,
      1,
      { fg: PALETTE.fg, sea: PALETTE.sea, textScale: 1.5 },
      100,
      true,
      box.y + box.height + 8,
    );
    const growthRect = growthRec.calls.find((c) => c.name === 'roundRect');
    expect(growthRect).toBeDefined();
    const growthY = Number(growthRect?.args[1]);
    const growthH = Number(growthRect?.args[3]);
    expect(growthY).toBeGreaterThanOrEqual(box.y + box.height + 8);
    expect(growthTitle.label.y - growthTitle.label.height / 2).toBeGreaterThanOrEqual(
      growthY + growthH,
    );

    // Planner and renderer share one content and width decision: on 550px at scale 1.5,
    // a 42-char title whose planner estimate overflows falls back in BOTH planner and renderer,
    // so the painted pill never exceeds the planned reservation.
    const mid = { width: 550, height: 480 };
    const midOutside = { sources: 1, links: 0, title: 'a'.repeat(42) };
    const midBox = outsideBounds(mid.width, 1.5, midOutside);
    expect(midBox.citation).toBe(false);
    const midRec = recordingContext();
    midRec.ctx.measureText = ((text: string) => ({
      width: text === 'a'.repeat(42) ? 450 : text.length * 9,
    })) as CanvasRenderingContext2D['measureText'];
    drawFrame(midRec.ctx, {
      plan: { ...plan, outside: midOutside },
      camera,
      viewport: mid,
      dpr: 1,
      palette: { ...PALETTE, textScale: 1.5 },
      selected: key,
      hovered: null,
      treeFocus: null,
      neighbourhood: null,
      asOf: null,
      lineMarks: null,
      pulses: [],
      counts: new Map(scene.world.islands.map((i) => [i.id, i.count])),
      kinds: new Map(scene.world.islands.map((i) => [i.id, i.kind])),
    });
    const midRect = midRec.calls.find(
      (c) => c.name === 'roundRect' && c.args[0] === midBox.x && c.args[1] === midBox.y,
    );
    expect(midRect).toBeDefined();
    expect(Number(midRect?.args[2])).toBeLessThanOrEqual(midBox.width);
    const midTexts = midRec.calls
      .filter((c) => c.name === 'fillText')
      .map((c) => String(c.args[0]));
    expect(midTexts).toContain('1 source outside view');
    expect(midTexts).not.toContain('a'.repeat(42));

    // On a wide 1280px screen at 16px default, a 300px single offscreen citation displays its title.
    const wide = { width: 1280, height: 800 };
    const widePlan = {
      ...plan,
      outside: { sources: 1, links: 0, title: 'A'.repeat(42) },
    };
    const wideRec = recordingContext();
    wideRec.ctx.measureText = ((text: string) => ({
      width: text === 'A'.repeat(42) ? 300 : text.length * 7,
    })) as CanvasRenderingContext2D['measureText'];
    drawFrame(wideRec.ctx, {
      plan: widePlan,
      camera,
      viewport: wide,
      dpr: 1,
      palette: { ...PALETTE, textScale: 1 },
      selected: key,
      hovered: null,
      treeFocus: null,
      neighbourhood: null,
      asOf: null,
      lineMarks: null,
      pulses: [],
      counts: new Map(scene.world.islands.map((i) => [i.id, i.count])),
      kinds: new Map(scene.world.islands.map((i) => [i.id, i.kind])),
    });
    const drawnTexts = wideRec.calls
      .filter((c) => c.name === 'fillText')
      .map((c) => String(c.args[0]));
    expect(drawnTexts).toContain('A'.repeat(42));
    expect(drawnTexts).not.toContain('1 source outside view');
  });

  it('suppresses colliding repository preview directory labels at 24px root', () => {
    const world = buildWorld([{ id: 'org', notes: 5 }], ['repo-a']);
    const reef = world.reefs[0];
    if (!reef) throw new Error('expected reef');
    const scene = buildScene({ ...world, reefs: [{ ...reef, x: 0, y: 0, r: 110 }] }, []);
    const plan = planFrame(scene, { x: 0, y: 0, zoom: 1 }, viewport, state({ textScale: 1.5 }));
    const previewItems = Array.from({ length: 7 }, (_, i) => ({
      node: `repo-a/${i === 3 ? 'directoryA' : i === 6 ? 'directoryB' : `f${i}`}`,
      kind: i === 3 || i === 6 ? ('dir' as const) : ('file' as const),
      files: 1,
      bytes: 100,
    }));
    withPath2D();
    const rec = recordingContext();
    rec.ctx.measureText = ((text: string) => ({
      width: text.length * 10,
    })) as CanvasRenderingContext2D['measureText'];
    drawFrame(rec.ctx, {
      plan,
      camera: { x: 0, y: 0, zoom: 1 },
      viewport,
      dpr: 1,
      palette: { ...PALETTE, textScale: 1.5 },
      selected: null,
      hovered: null,
      treeFocus: null,
      neighbourhood: null,
      asOf: null,
      lineMarks: null,
      pulses: [],
      previewItems,
      counts: new Map(scene.world.islands.map((i) => [i.id, i.count])),
      kinds: new Map(scene.world.islands.map((i) => [i.id, i.kind])),
    });
    const dirDraws = rec.calls
      .filter(
        (c) => c.name === 'fillText' && (c.args[0] === 'directoryA' || c.args[0] === 'directoryB'),
      )
      .map((c) => String(c.args[0]));
    expect(dirDraws).toEqual(['directoryA']);
  });
});

describe('the palette', () => {
  it('takes every colour from the token sheet, so the map follows the theme (issue 705)', () => {
    const page = document.createElement('div');
    document.body.append(page);
    const colours = () => {
      return Object.entries<string | number | Record<string, string>>({ ...readPalette(page) })
        .filter(([key]) => key !== 'font' && key !== 'textScale')
        .flatMap(([, v]) =>
          typeof v === 'string' ? [v] : typeof v === 'object' ? Object.values(v) : [],
        );
    };
    // Each theme gives every token a value of its own, so a fixed colour would show.
    for (const theme of ['light', 'dark']) {
      for (const [, name] of tokens.matchAll(/^\s*--([a-z0-9-]+):/gm))
        page.style.setProperty(`--${name ?? ''}`, `${theme} ${name ?? ''}`);
      expect(colours().filter((c) => !c.startsWith(`${theme} `))).toEqual([]);
      expect(readPalette(page)).toMatchObject({
        sea: `${theme} map`,
        ground: `${theme} map-ground`,
        line: `${theme} map-line`,
        fg: `${theme} map-ink`,
        fgMuted: `${theme} map-ink-muted`,
        // As the dots in the list: AtlasTree's `bg-vault-org` and so on.
        vault: {
          org: `${theme} vault-org`,
          team: `${theme} vault-team`,
          person: `${theme} vault-person`,
          agent: `${theme} vault-agent`,
        },
      });
    }
    page.style.fontSize = '24px';
    expect(readPalette(page).textScale).toBe(1.5);
    page.style.fontSize = '20px';
    expect(readPalette(page).textScale).toBe(1.25);
    page.style.fontSize = '16px';
    expect(readPalette(page).textScale).toBe(1);
    page.remove();
  });
});
