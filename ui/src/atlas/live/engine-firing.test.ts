// The engine paints a write's evidence trails from its note (design spec 8.6), and the
// write itself, without a trail, as its line growing in its note. Reduced motion paints
// a still outline with no trail.

import { renderHook } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it } from 'vitest';

import { SESSION } from '../../test/fixtures';
import { AtlasEngine, type EngineInputs } from '../engine';
import { answerFromWorld, makeFixtureWorld } from '../fixture';
import { useAtlasFiring, type AtlasPulse } from '../firing';
import { NO_FILTERS, buildScene, buildWorld, type LoadedVault } from '../model';
import { quietCanvas } from '../test-helpers';

const fixture = makeFixtureWorld(SESSION.vaults.read, 40);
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
  fixture.reefs,
);
const scene = buildScene(world, loaded);
const [first, second] = [...scene.notes.values()];
if (!first || !second) throw new Error('fixture too small');

const noop = () => undefined;
const inputs: EngineInputs = {
  scene,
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
  onSelectNote: noop,
  onFocusVault: noop,
  onFocusNote: noop,
  onOpenNote: noop,
  onView: noop,
};

let engine: AtlasEngine | null = null;
beforeEach(() => {
  quietCanvas();
});
afterEach(() => {
  engine?.dispose();
  engine = null;
  document.documentElement.style.removeProperty('--duration-fast');
});

function start() {
  const box = document.createElement('div');
  const canvas = document.createElement('canvas');
  box.append(canvas);
  document.body.append(box);
  engine = new AtlasEngine(canvas, box, inputs);
  return engine;
}

function fire(pulse: AtlasPulse) {
  renderHook(() => useAtlasFiring()).result.current.fire(pulse);
}

const at = (n: typeof first) => ({ vault: n.note.vault, note: n.note.path });

describe('the engine paints a write', () => {
  it('runs its evidence trails from its note, and grows the write with no trail', () => {
    document.documentElement.style.setProperty('--duration-fast', '120ms');
    const e = start();
    fire({ kind: 'write', places: [at(first)], from: at(second) });
    fire({ kind: 'evidence', places: [at(second)], from: at(first) });
    const [write, trail] = e.livePulses;
    expect(write).toMatchObject({ kind: 'write', still: false });
    expect(write?.fromX).toBeUndefined();
    expect(trail).toMatchObject({
      kind: 'evidence',
      x: second.x,
      y: second.y,
      fromX: first.x,
      fromY: first.y,
    });
  });

  it('pulses places drawn at one point once', () => {
    document.documentElement.style.setProperty('--duration-fast', '120ms');
    const e = start();
    // Notes the map has not loaded are drawn at their vault's island.
    const vault = first.note.vault;
    fire({
      kind: 'evidence',
      places: [
        { vault, note: 'not-loaded/a.md' },
        { vault, note: 'not-loaded/b.md' },
      ],
      from: at(second),
    });
    expect(e.livePulses).toHaveLength(1);
  });

  it('paints a still outline with no trail under reduced motion', () => {
    const e = start();
    fire({ kind: 'evidence', places: [at(second)], from: at(first) });
    expect(e.livePulses[0]).toMatchObject({ kind: 'evidence', still: true });
    expect(e.livePulses[0]?.fromX).toBeUndefined();
  });
});
