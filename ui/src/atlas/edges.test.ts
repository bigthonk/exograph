// The selection's supersedes and evidence edges (design spec 8.1, 8.3): read from
// `links` answers, planned only between notes the filters show, and painted as the
// spec's table says: evidence 1px dotted, supersedes 1.5px solid with an arrow at the
// replacement.

import { afterEach, describe, expect, it, vi } from 'vitest';

import type { Link, NoteLoc } from '../api/generated';
import { AtlasEngine } from './engine';
import { answerFromWorld, makeFixtureWorld, type FixtureWorld } from './fixture';
import { noteKey, type PlacedNote } from './layout';
import { evidenceOf, supersedesAt } from './links';
import { planFrame, type FrameState } from './lod';
import { NO_FILTERS, buildScene, buildWorld, type LoadedVault, type Scene } from './model';
import { drawFrame, type LivePulse, type Palette } from './render';
import { RecordingPath, recordingContext, withPath2D } from './test-helpers';

const VAULTS = ['org', 'team/platform'];
const viewport = { width: 1280, height: 800 };
const CHECKSUM = `sha256:${'0'.repeat(64)}`;

function sceneOf(): { scene: Scene; fixture: FixtureWorld } {
  const fixture = makeFixtureWorld(VAULTS, 200);
  const loaded: LoadedVault[] = fixture.vaults.map((v) => {
    const answer = answerFromWorld(fixture, { vault: v.id }, { pageSize: 100_000 });
    return {
      id: v.id,
      folders: answer.vaults[0]?.folders ?? [],
      sources: answer.vaults[0]?.sources ?? [],
      edges: [],
    };
  });
  const world = buildWorld(
    fixture.vaults.map((v) => ({ id: v.id, notes: v.notes.length })),
    [...fixture.reefs, 'acme/api'],
  );
  return { scene: buildScene(world, loaded), fixture };
}

function notesOf(scene: Scene, vault: string): PlacedNote[] {
  return [...scene.notes.values()].filter((n) => n.note.vault === vault);
}

const loc = (note: PlacedNote | { vault: string; path: string }, lineId?: string): NoteLoc => {
  const at = 'note' in note ? note.note : note;
  return {
    vault: at.vault,
    note: at.path,
    checksum: CHECKSUM,
    ...(lineId ? { line_id: lineId, lines: [3, 3] as [number, number] } : {}),
  };
};

const supersedes = (from: NoteLoc, to: NoteLoc): Link => ({
  kind: 'relation',
  name: 'supersedes',
  from,
  to,
  depth: 1,
});

const state = (patch: Partial<FrameState> = {}): FrameState => ({
  selected: null,
  hovered: null,
  focusedVault: null,
  neighbourhood: null,
  filters: NO_FILTERS,
  asOf: null,
  ...patch,
});

it('keeps a selected disc visible immediately when the panel narrows the reduced-motion canvas', () => {
  const { scene } = sceneOf();
  const [note] = notesOf(scene, 'org');
  if (!note) throw new Error('fixture too small');
  let resize: (() => void) | undefined;
  vi.stubGlobal(
    'ResizeObserver',
    class {
      constructor(callback: () => void) {
        resize = callback;
      }
      observe() {}
      disconnect() {}
    },
  );
  const root = document.documentElement;
  const duration = root.style.getPropertyValue('--duration-slow');
  root.style.setProperty('--duration-slow', '0ms');
  const box = document.createElement('div');
  const canvas = document.createElement('canvas');
  let width = 1280;
  vi.spyOn(box, 'getBoundingClientRect').mockImplementation(() => new DOMRect(0, 0, width, 800));
  const engine = new AtlasEngine(canvas, box, {
    ...state(),
    scene,
    selected: note.key,
    completeVaults: new Set(),
    treeFocus: null,
    lineMarks: null,
    extraEdges: [],
    counts: new Map(),
    onSelectNote: vi.fn(),
    onFocusVault: vi.fn(),
    onFocusNote: vi.fn(),
    onOpenNote: vi.fn(),
    onView: vi.fn(),
  });
  try {
    engine.frameNotes(new Set([note.key]));
    const zoom = engine.zoom;
    engine.pan(480, 0);
    width = 960;
    resize?.();
    expect(engine.zoom).toBe(zoom);
    canvas.dispatchEvent(new MouseEvent('pointermove', { clientX: 480, clientY: 400 }));
    expect(canvas.style.cursor).toBe('pointer');
  } finally {
    engine.dispose();
    root.style.setProperty('--duration-slow', duration);
    vi.unstubAllGlobals();
  }
});

it('keeps a same-folder decision relation readable at reveal zoom', () => {
  const world = makeFixtureWorld(['org'], 10);
  const vault = world.vaults[0];
  if (!vault) throw new Error('fixture too small');
  const notes = vault.notes.map((n, i) => ({ ...n, path: `projects/${i}.md` }));
  const scene = buildScene(buildWorld([{ id: 'org', notes: 10 }], []), [
    {
      id: 'org',
      folders: [{ path: 'projects', notes }],
      sources: [],
      edges: [
        {
          kind: 'relation',
          name: 'depends_on',
          from: { vault: 'org', note: 'projects/4.md' },
          to: { vault: 'org', note: 'projects/8.md' },
        },
      ],
    },
  ]);
  const selected = scene.notes.get(noteKey('org', 'projects/4.md'));
  if (!selected) throw new Error('missing selection');
  const plan = planFrame(
    scene,
    { x: selected.x, y: selected.y, zoom: 0.8 },
    viewport,
    state({ selected: selected.key }),
  );
  expect(plan.edgeLabels.map((l) => l.text)).toEqual(['depends on']);
  expect(plan.titles.map((t) => t.note.note.path)).toContain('projects/8.md');
});

it('keeps the labels of parallel links clear of one another and of titles', () => {
  const { scene } = sceneOf();
  const [from] = notesOf(scene, 'org');
  const [toNote] = notesOf(scene, 'team/platform');
  if (!from || !toNote) throw new Error('fixture too small');
  const plan = planFrame(
    scene,
    { x: (from.x + toNote.x) / 2, y: (from.y + toNote.y) / 2, zoom: 1 },
    viewport,
    state({
      selected: from.key,
      extraEdges: [
        { kind: 'supersedes', from, toNote },
        { kind: 'evidence', from, toNote },
      ],
    }),
  );
  expect(plan.edgeLabels.map((label) => label.text)).toEqual(['supersedes', 'had read']);
  for (const a of plan.edgeLabels) {
    for (const b of [...plan.edgeLabels, ...plan.titles.map((t) => t.label)]) {
      if (a === b) continue;
      expect(
        Math.abs(a.x - b.x) * 2 >= a.width + b.width ||
          Math.abs(a.y - b.y) * 2 >= a.height + b.height,
      ).toBe(true);
    }
  }
});

it('labels links to sources on the shelf and code on the reef', () => {
  const { scene } = sceneOf();
  const [from] = notesOf(scene, 'org');
  const source = scene.vaults.get('org')?.shelf[0];
  const reef = scene.world.reefByRepo.get('acme/api');
  if (!from || !source || !reef) throw new Error('fixture too small');
  const plan = planFrame(
    scene,
    { x: from.x, y: from.y, zoom: 1 },
    viewport,
    state({
      selected: from.key,
      extraEdges: [
        { kind: 'citation', from, toShelf: { ...source, x: from.x + 490, y: from.y + 210 } },
        { kind: 'anchor', from, toReef: { ...reef, x: from.x - 490, y: from.y - 210 } },
      ],
    }),
  );
  expect(plan.edgeLabels.map((l) => l.text)).toEqual(['cites', 'anchors to']);
});

describe('supersedes edges from links', () => {
  it('run from the replacing note to the replaced one, both ways round the selection', () => {
    const { scene } = sceneOf();
    const [a, b, c] = notesOf(scene, 'org');
    const [d] = notesOf(scene, 'team/platform');
    if (!a || !b || !c || !d) throw new Error('fixture too small');
    const links: Link[] = [
      // a's line replaces a line of b; c's line replaces a line of a; d's line replaces a's.
      supersedes(loc(a, 'aaaaaaaaaaaa'), loc(b, 'bbbbbbbbbbbb')),
      supersedes(loc(c, 'cccccccccccc'), loc(a, 'aaaaaaaaaaa2')),
      supersedes(loc(d, 'dddddddddddd'), loc(a, 'aaaaaaaaaaa3')),
      // The same pair twice is one edge.
      supersedes(loc(a, 'aaaaaaaaaaa4'), loc(b, 'bbbbbbbbbbb2')),
      // Other relations, and a line replacing one of its own note, are not drawn.
      { kind: 'relation', name: 'depends_on', from: loc(a), to: loc(c), depth: 1 },
      supersedes(loc(a, 'aaaaaaaaaaa5'), loc(a, 'aaaaaaaaaaa6')),
    ];
    const { edges, items } = supersedesAt(scene, a.key, links);
    expect(edges.map((e) => [e.kind, e.from.key, e.toNote?.key])).toEqual([
      ['supersedes', a.key, b.key],
      ['supersedes', c.key, a.key],
      ['supersedes', d.key, a.key],
    ]);
    expect(items.map((i) => [i.direction, noteKey(i.vault, i.note), i.lineId])).toEqual([
      ['replaces', b.key, 'bbbbbbbbbbbb'],
      ['replaces', b.key, 'bbbbbbbbbbb2'],
      ['replaced_by', c.key, 'cccccccccccc'],
      ['replaced_by', d.key, 'dddddddddddd'],
    ]);
    expect(items.every((i) => i.target !== undefined)).toBe(true);
    const focused = supersedesAt(scene, a.key, links, 'aaaaaaaaaaa2');
    expect(focused.items).toEqual(items);
    expect(focused.edges.map((e) => e.from.key)).toEqual([c.key]);
  });

  it('never leads into a vault the overview did not list, and lists a step not drawn', () => {
    const { scene } = sceneOf();
    const [a] = notesOf(scene, 'org');
    if (!a) throw new Error('fixture too small');
    const { edges, items } = supersedesAt(scene, a.key, [
      supersedes(loc({ vault: 'team/secret', path: 'plans.md' }, 'eeeeeeeeeeee'), loc(a, 'a1')),
      supersedes(loc(a, 'a2'), loc({ vault: 'org', path: 'not-loaded.md' }, 'ffffffffffff')),
    ]);
    expect(edges).toEqual([]);
    expect(items).toEqual([
      {
        direction: 'replaces',
        vault: 'org',
        note: 'not-loaded.md',
        lineId: 'ffffffffffff',
        target: undefined,
      },
    ]);
  });
});

describe('evidence edges from links', () => {
  it('run from the line’s note to each note and repository its author had read', () => {
    const { scene, fixture } = sceneOf();
    const [a, b] = notesOf(scene, 'org');
    const [d] = notesOf(scene, 'team/platform');
    const source = fixture.vaults[0]?.sources[0];
    if (!a || !b || !d || !source) throw new Error('fixture too small');
    const from = loc(a, 'aaaaaaaaaaaa');
    const evidence = (to: Link['to']): Link => ({ kind: 'evidence', from, to, depth: 1 });
    const { edges, items, notes } = evidenceOf(scene, a.key, [
      evidence(loc(b)),
      evidence(loc(d)),
      evidence(loc(b)),
      evidence(loc({ vault: 'org', path: source.path })),
      evidence({ repo: 'acme/api', path: 'src/lib.rs', commit: 'a'.repeat(40), lines: [1, 9] }),
      evidence({ repo: 'acme/api', commit: 'b'.repeat(40) }),
      // Never counted or named: a vault the overview did not list.
      evidence(loc({ vault: 'team/secret', path: 'plans.md' })),
    ]);
    expect(notes).toBe(3);
    expect(
      items.map((i) => (i.kind === 'note' ? `${i.vault}/${i.note}` : `${i.kind}:${i.repo}`)),
    ).toEqual([
      `org/${b.note.path}`,
      `team/platform/${d.note.path}`,
      `org/${source.path}`,
      'code:acme/api',
      'commit:acme/api',
    ]);
    expect(JSON.stringify(items)).not.toContain('secret');
    // One edge per end: the notes, the source's shelf cell, and the repository's reef.
    expect(
      edges.map(
        (e) =>
          e.toNote?.key ?? (e.toShelf ? `shelf:${e.toShelf.path}` : `reef:${e.toReef?.repo ?? ''}`),
      ),
    ).toEqual([b.key, d.key, `shelf:${source.path}`, 'reef:acme/api']);
    expect(edges.every((e) => e.kind === 'evidence' && e.from.key === a.key)).toBe(true);
  });

  it('keeps only the selected note’s own lines', () => {
    const { scene } = sceneOf();
    const [a, b] = notesOf(scene, 'org');
    if (!a || !b) throw new Error('fixture too small');
    const { edges, notes } = evidenceOf(scene, a.key, [
      { kind: 'evidence', from: loc(b, 'bbbbbbbbbbbb'), to: loc(a), depth: 1 },
    ]);
    expect(edges).toEqual([]);
    expect(notes).toBe(0);
  });
});

describe('the selection’s extra edges', () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  function extraOf(scene: Scene) {
    const [a, b] = notesOf(scene, 'org');
    if (!a || !b) throw new Error('fixture too small');
    const replaced = supersedesAt(scene, a.key, [
      supersedes(loc(a, 'aaaaaaaaaaaa'), loc(b, 'bbbbbbbbbbbb')),
    ]).edges;
    const read = evidenceOf(scene, a.key, [
      { kind: 'evidence', from: loc(a, 'aaaaaaaaaaaa'), to: loc(b), depth: 1 },
    ]).edges;
    return { a, b, extra: [...replaced, ...read] };
  }

  it('are planned from zoom 0.35 between notes the filters show, never in the fit view', () => {
    const { scene } = sceneOf();
    const { a, b, extra } = extraOf(scene);
    const camera = { x: a.x, y: a.y, zoom: 0.5 };
    const plan = planFrame(scene, camera, viewport, state({ selected: a.key, extraEdges: extra }));
    expect(plan.edges.filter((e) => e.kind === 'supersedes' || e.kind === 'evidence')).toHaveLength(
      2,
    );
    const hidden = planFrame(
      scene,
      camera,
      viewport,
      state({
        selected: a.key,
        extraEdges: extra,
        filters: { ...NO_FILTERS, folder: b.folder === a.folder ? '\u0000' : a.folder },
        focusedVault: 'org',
      }),
    );
    expect(hidden.edges.some((e) => e.kind === 'supersedes' || e.kind === 'evidence')).toBe(false);
    const fit = planFrame(scene, { ...camera, zoom: 0.2 }, viewport, state({ extraEdges: extra }));
    expect(fit.edges).toEqual([]);
  });

  it('are painted dotted for evidence and with an arrow at the replacement for supersedes', () => {
    const { scene } = sceneOf();
    const { a, b, extra } = extraOf(scene);
    withPath2D();
    const recorded = recordingContext();
    const camera = { x: (a.x + b.x) / 2, y: (a.y + b.y) / 2, zoom: 0.8 };
    const s = state({ selected: a.key, extraEdges: extra });
    drawFrame(recorded.ctx, {
      plan: planFrame(scene, camera, viewport, s),
      camera,
      viewport,
      dpr: 1,
      palette: PALETTE,
      selected: a.key,
      hovered: null,
      treeFocus: null,
      neighbourhood: null,
      asOf: null,
      lineMarks: null,
      pulses: [],
      counts: new Map(),
      reefs: scene.world.reefs,
      shelves: new Map(),
      kinds: new Map(scene.world.islands.map((i) => [i.id, i.kind])),
    });
    // Evidence: round dots, 3px apart on screen.
    const dashes = recorded.calls
      .filter((c) => c.name === 'setLineDash')
      .map((c) => (c.args[0] as number[]).map((n) => Math.round(n * camera.zoom * 100) / 100));
    expect(dashes).toContainEqual([0.01, 3]);
    // Supersedes: one filled arrowhead whose tip touches the replacing note's disc.
    const heads = recorded.calls
      .filter((c) => c.name === 'fill' && c.args[0] instanceof RecordingPath)
      .map((c) => c.args[0] as RecordingPath)
      .filter((p) => p.count('close') === 1 && p.count('lineTo') === 2 && p.count('arc') === 0);
    expect(heads).toHaveLength(1);
    const tip = heads[0]?.ops[0]?.args ?? [];
    const distance = Math.hypot((tip[0] ?? 0) - a.x, (tip[1] ?? 0) - a.y);
    expect(distance).toBeCloseTo(a.r + 1.5 / camera.zoom, 5);
  });
});

describe('a write’s evidence trails (spec 8.6)', () => {
  function drawPulses(pulses: LivePulse[]) {
    const { scene } = sceneOf();
    withPath2D();
    const recorded = recordingContext();
    const camera = { x: 0, y: 0, zoom: 1 };
    drawFrame(recorded.ctx, {
      plan: planFrame(scene, camera, viewport, state()),
      camera,
      viewport,
      dpr: 1,
      palette: PALETTE,
      selected: null,
      hovered: null,
      treeFocus: null,
      neighbourhood: null,
      asOf: null,
      lineMarks: null,
      pulses,
      counts: new Map(),
      reefs: scene.world.reefs,
      shelves: new Map(),
      kinds: new Map(scene.world.islands.map((i) => [i.id, i.kind])),
    });
    return recorded;
  }
  const trail = (kind: LivePulse['kind'], still = false): LivePulse => ({
    kind,
    x: 100,
    y: 40,
    r: 6,
    progress: 0.5,
    fromX: 0,
    fromY: 0,
    still,
  });

  it('run as a line from the written note to the dot on its way to the evidence', () => {
    const recorded = drawPulses([trail('evidence')]);
    const moves = recorded.calls.filter((c) => c.name === 'moveTo').map((c) => c.args);
    const lines = recorded.calls.filter((c) => c.name === 'lineTo').map((c) => c.args);
    expect(moves).toContainEqual([0, 0]);
    expect(lines).toContainEqual([50, 20]);
    // In the evidence edge's colour, as the selection's evidence edges are drawn.
    const stroked = recorded.calls.find((c) => c.name === 'lineTo');
    expect(stroked?.stroke).toBe(PALETTE.edge.evidence);
  });

  it('are a dot alone for a traversal, and a still outline under reduced motion', () => {
    for (const pulse of [trail('traverse'), trail('evidence', true)]) {
      const recorded = drawPulses([pulse]);
      expect(recorded.calls.filter((c) => c.name === 'lineTo')).toEqual([]);
    }
  });
});

const PALETTE: Palette = {
  sea: '#d7e3e8',
  land: '#f7f1e4',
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
