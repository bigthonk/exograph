// The marks are the map's own ink: each lies inside a disc that drawFrame fills, at the
// same place, and nothing the map leaves out has one.

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { fitBounds, worldToScreen, type Camera } from '../camera';
import { planFrame } from '../lod';
import { hitIsland, NO_FILTERS, type Scene } from '../model';
import { drawFrame, readPalette } from '../render';
import { recordingContext, RecordingPath } from '../test-helpers';
import { ambientScene, restingInputs } from './fixture';
import { marksOf, type MapInputs } from './marks';

const viewport = { width: 1440, height: 860 };
const one = ambientScene();
const three = ambientScene(['org', 'team/platform', 'person/alice']);

/**
 * Every circle the map fills in its ink, as "x,y" and the largest radius there that is left
 * of the ink once its outline is drawn over its edge.
 */
function filledDiscs(inputs: MapInputs, camera: Camera): Map<string, number> {
  const { ctx, calls } = recordingContext();
  const palette = readPalette();
  const fills: Array<{ path: RecordingPath; color: unknown; outline: number }> = [];
  const spied = new Proxy(ctx, {
    get(target, prop) {
      const value: unknown = Reflect.get(target, prop);
      if (prop === 'stroke')
        return (path?: unknown) => {
          const outlined = fills.find((f) => f.path === path);
          if (outlined && target.strokeStyle === palette.land) outlined.outline = target.lineWidth;
        };
      if (prop !== 'fill') return value;
      return (path?: unknown) => {
        if (path instanceof RecordingPath)
          fills.push({ path, color: target.fillStyle, outline: 0 });
      };
    },
  });
  drawFrame(spied, {
    plan: planFrame(inputs.scene, camera, viewport, {
      ...inputs,
      hovered: null,
      focusedVault: 'org',
      openGroup: inputs.openGroup ?? null,
    }),
    camera,
    viewport,
    dpr: 1,
    palette,
    selected: null,
    hovered: null,
    inkFilters: inputs.filters,
    inkScene: inputs.scene,
    treeFocus: null,
    neighbourhood: null,
    asOf: inputs.asOf,
    lineMarks: null,
    pulses: [],
    counts: new Map(),
    kinds: new Map(inputs.scene.world.islands.map((i) => [i.id, i.kind])),
  });
  expect(calls.length).toBeGreaterThan(0);
  const discs = new Map<string, number>();
  for (const { path, color, outline } of fills) {
    if (color === palette.land) continue;
    for (const { op, args } of path.ops) {
      if (op !== 'arc') continue;
      const [x = 0, y = 0, r = 0] = args;
      const place = `${String(x)},${String(y)}`;
      discs.set(place, Math.max(r - outline / 2, discs.get(place) ?? 0));
    }
  }
  return discs;
}

const middle = (scene: Scene, zoom: number): Camera => {
  const { bounds } = scene.world;
  return {
    x: (bounds.minX + bounds.maxX) / 2,
    y: (bounds.minY + bounds.maxY) / 2,
    zoom,
  };
};

beforeEach(() => {
  // The curves between folders, which the shared recorder does not know; no disc is one.
  vi.stubGlobal(
    'Path2D',
    class extends RecordingPath {
      bezierCurveTo(...args: number[]) {
        this.ops.push({ op: 'bezier', args });
      }
    },
  );
  // The map takes its ink and its paper from the token sheet, which jsdom does not load:
  // without one both are the same grey, and no disc could be told from its outline.
  const { style } = document.documentElement;
  style.setProperty('--map', '#ffffff');
  style.setProperty('--map-ink', '#141414');
});
afterEach(() => {
  document.documentElement.removeAttribute('style');
  vi.unstubAllGlobals();
});

describe('the marks of the idle layer', () => {
  it.each([
    ['one vault, fitted', one, fitBounds(one.world.bounds, viewport)],
    ['one vault, with titles', one, middle(one, 0.9)],
    ['one vault, close', one, middle(one, 2)],
    ['three vaults, discs', three, middle(three, 0.5)],
    ['three vaults, with titles', three, middle(three, 0.9)],
    ['three vaults, close', three, middle(three, 2)],
  ])('lie inside the ink the map draws: %s', (_, scene, camera) => {
    const inputs = restingInputs(scene);
    const marks = marksOf(inputs, camera, viewport);
    const discs = filledDiscs(inputs, camera);
    expect(marks.length).toBeGreaterThan(20);
    for (const mark of marks) {
      const note = scene.notes.get(mark.key);
      expect([mark.x, mark.y]).toEqual([note?.x, note?.y]);
      const ink = discs.get(`${String(mark.x)},${String(mark.y)}`) ?? Number.NaN;
      expect(mark.r).toBeLessThanOrEqual(ink + 1e-9);
    }
    expect(new Set(marks.map((m) => m.key)).size).toBe(marks.length);
  });

  it('are most of the 1,200 notes of the fitted map', () => {
    expect(one.notes.size).toBe(1200);
    const marks = marksOf(restingInputs(one), fitBounds(one.world.bounds, viewport), viewport);
    expect(marks.length).toBeGreaterThan(1000);
    // Some lie under a folder's name or count, and stay still.
    expect(marks.length).toBeLessThan(1200);
  });

  it.each([
    ['over the closed folders', one, fitBounds(one.world.bounds, viewport), 6],
    ['with titles', one, middle(one, 0.9), 10],
    ['with titles on islands', three, middle(three, 0.9), 10],
  ])('leave every name and count alone: %s', (_, scene, camera, least) => {
    const inputs = restingInputs(scene);
    const plan = planFrame(scene, camera, viewport, {
      ...inputs,
      hovered: null,
      openGroup: null,
      focusedVault: hitIsland(scene.world, camera.x, camera.y)?.id ?? null,
    });
    const labels = [
      ...plan.titles.map((t) => t.label),
      ...plan.folders.map((f) => f.label),
      ...plan.islands.map((i) => i.label),
      ...plan.groups.flatMap((g) => [g.name, g.count]),
      ...plan.reefs.map((r) => r.label),
    ].filter((l) => l !== null);
    expect(labels.length).toBeGreaterThanOrEqual(least);
    const under = ({ x, y, r }: { x: number; y: number; r: number }) => {
      const at = worldToScreen(camera, viewport, x, y);
      // The names' halo is half of a 5 px stroke.
      const reach = r * camera.zoom + 2.5;
      return labels.some(
        (l) =>
          Math.abs(at.x - l.x) < l.width / 2 + reach && Math.abs(at.y - l.y) < l.height / 2 + reach,
      );
    };
    expect(marksOf(inputs, camera, viewport).filter(under)).toEqual([]);
  });

  it('leave out what the filters hide, hollow rings, and what is off screen', () => {
    const fitted = fitBounds(one.world.bounds, viewport);
    const folder = one.world.groups?.[0]?.path ?? '';
    const filtered = marksOf(
      {
        ...restingInputs(one),
        focusedVault: 'org',
        filters: { ...NO_FILTERS, folder, kinds: new Set(['human']) },
      },
      fitted,
      viewport,
    );
    expect(filtered.length).toBeGreaterThan(0);
    for (const { key } of filtered) {
      expect(one.notes.get(key)?.folder).toBe(folder);
      expect(one.notes.get(key)?.note.kinds.human).toBeGreaterThan(0);
    }

    const near = middle(three, 0.5);
    const close = marksOf(restingInputs(three), near, viewport);
    for (const mark of close) {
      expect(three.notes.get(mark.key)?.note.lines).toBeGreaterThan(0);
      const at = worldToScreen(near, viewport, mark.x, mark.y);
      const r = mark.r * near.zoom;
      expect(at.x).toBeGreaterThanOrEqual(-r);
      expect(at.y).toBeGreaterThanOrEqual(-r);
      expect(at.x).toBeLessThanOrEqual(viewport.width + r);
      expect(at.y).toBeLessThanOrEqual(viewport.height + r);
    }
  });

  it('are none where the map draws islands only', () => {
    expect(marksOf(restingInputs(three), middle(three, 0.2), viewport)).toEqual([]);
  });
});
