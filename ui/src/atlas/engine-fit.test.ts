// The first view is the fit view (design spec 8.1), whichever comes first: the map, or
// the canvas's final size. Once the person has the map, a new size leaves it alone.

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { fitBounds, type Viewport } from './camera';
import { AtlasEngine, type EngineInputs } from './engine';
import { NO_FILTERS, buildScene, buildWorld } from './model';
import { quietCanvas } from './test-helpers';

// The vaults of the end-to-end journeys: one island fills the height of the map.
const world = buildWorld(
  [
    { id: 'agent/alice-assistant', notes: 0 },
    { id: 'org', notes: 3 },
    { id: 'person/alice', notes: 2 },
    { id: 'team/platform', notes: 1200 },
  ],
  [],
);
const empty = buildScene(buildWorld([], []), []);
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
};

// The sizes an atlas had as it opened in a browser: 6 pixels taller once laid out.
const MOUNTED = { width: 910, height: 615 };
const SETTLED = { width: 910, height: 621 };
const fitted = (size: Viewport) => fitBounds(world.bounds, size).zoom;

describe('the first view', () => {
  let engine: AtlasEngine;
  let canvas: HTMLCanvasElement;
  let resizeTo: (size: Viewport) => void;

  beforeEach(() => {
    quietCanvas();
    // Moves arrive at once, so the zoom read after one is where it ended.
    document.documentElement.style.setProperty('--duration-slow', '0ms');
    let size: Viewport = MOUNTED;
    let observed = () => {};
    vi.stubGlobal(
      'ResizeObserver',
      class {
        constructor(callback: () => void) {
          observed = callback;
        }
        observe() {}
        disconnect() {}
      },
    );
    const box = document.createElement('div');
    vi.spyOn(box, 'getBoundingClientRect').mockImplementation(
      () => new DOMRect(0, 0, size.width, size.height),
    );
    canvas = document.createElement('canvas');
    canvas.setPointerCapture = () => {};
    engine = new AtlasEngine(canvas, box, { ...inputs, scene: empty });
    resizeTo = (next) => {
      size = next;
      observed();
    };
  });
  afterEach(() => {
    engine.dispose();
    document.documentElement.style.removeProperty('--duration-slow');
    vi.unstubAllGlobals();
  });

  it('is the fit of the size the canvas settles at, when the map comes after it', () => {
    resizeTo(SETTLED);
    engine.update(inputs);
    expect(engine.zoom).toBe(fitted(SETTLED));
  });

  it('is the same fit when the map comes before the canvas has settled', () => {
    engine.update(inputs);
    expect(engine.zoom).toBe(fitted(MOUNTED));
    expect(fitted(MOUNTED)).not.toBe(fitted(SETTLED));
    // It can settle in several steps.
    resizeTo({ width: 910, height: 618 });
    resizeTo(SETTLED);
    expect(engine.zoom).toBe(fitted(SETTLED));
    engine.fit();
    expect(engine.zoom).toBe(fitted(SETTLED));
  });

  const vault = world.islands[0]?.id ?? '';
  it.each<[string, () => void]>([
    ['zoomed', () => engine.zoomBy(1.25)],
    ['panned', () => engine.pan(96, 0)],
    ['fitted by hand', () => engine.fit()],
    ['shown a vault that is in view', () => engine.revealVault(vault)],
    ['asked for a note', () => engine.revealNote('org\u0000a.md')],
    ['given a selected note', () => engine.update({ ...inputs, selected: 'org\u0000a.md' })],
    ['pressed', () => canvas.dispatchEvent(new MouseEvent('pointerdown', { button: 0 }))],
  ])('is left alone by a new size once it was %s', (_, touch) => {
    engine.update(inputs);
    touch();
    // Its centre as well as its zoom: a pan changes the centre alone.
    const camera = { ...engine['camera'] };
    resizeTo(SETTLED);
    expect(engine['camera']).toEqual(camera);
  });
});
