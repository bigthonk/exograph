// The atlas's geometry: deterministic layout (spec 8.1), the camera's pan, zoom and fit,
// and disc sizes.

import { describe, expect, it } from 'vitest';

import {
  FIT_MARGIN,
  MAX_ZOOM,
  MIN_ZOOM,
  fitBounds,
  interpolate,
  panBy,
  screenToWorld,
  worldToScreen,
  zoomAt,
} from './camera';
import { makeFixtureWorld } from './fixture';
import { discRadius, layoutVault, layoutWorld, vaultKind } from './layout';
import { tickIndex } from './scrub';

const VAULTS = ['org', 'team/platform', 'team/payments', 'person/ada', 'agent/cursor-ada'];

function worldOf(ids = VAULTS, notes = 1000) {
  const fixture = makeFixtureWorld(ids, notes);
  const layout = layoutWorld(
    fixture.vaults.map((v) => ({ id: v.id, notes: v.notes.length })),
    fixture.reefs,
  );
  return { fixture, layout };
}

describe('the layout', () => {
  it('is the same for the same readable vaults, whatever order they come in', () => {
    const a = worldOf().layout;
    const b = layoutWorld(
      [...worldOf().fixture.vaults].reverse().map((v) => ({ id: v.id, notes: v.notes.length })),
      [...worldOf().fixture.reefs].reverse(),
    );
    expect(b.islands.map((i) => [i.id, i.cx, i.cy, i.r])).toEqual(
      a.islands.map((i) => [i.id, i.cx, i.cy, i.r]),
    );
    expect(b.reefs).toEqual(a.reefs);
  });

  it('keeps islands apart, with sea between them', () => {
    const { islands } = worldOf().layout;
    for (const a of islands) {
      for (const b of islands) {
        if (a === b) continue;
        expect(Math.hypot(a.cx - b.cx, a.cy - b.cy)).toBeGreaterThan(a.r + b.r);
      }
    }
  });

  it('places every note of a vault on its island, and the same note in the same place', () => {
    const { fixture, layout } = worldOf();
    for (const vault of fixture.vaults) {
      const island = layout.byId.get(vault.id);
      if (!island) throw new Error(vault.id);
      const folders = new Map<string, typeof vault.notes>();
      for (const note of vault.notes) {
        const top = note.path.includes('/') ? (note.path.split('/')[0] ?? '') : '';
        folders.set(top, [...(folders.get(top) ?? []), note]);
      }
      const asFolders = [...folders].map(([path, notes]) => ({ path, notes }));
      const placed = layoutVault(island, asFolders, vault.sources);
      expect(placed.notes).toHaveLength(vault.notes.length);
      for (const note of placed.notes) {
        expect(Math.hypot(note.x - island.cx, note.y - island.cy)).toBeLessThan(island.r);
      }
      // The answer's folder order does not matter: places depend on paths only.
      const again = layoutVault(island, [...asFolders].reverse(), [...vault.sources].reverse());
      expect(again.notes.map((n) => [n.key, n.x, n.y])).toEqual(
        expect.arrayContaining(placed.notes.map((n) => [n.key, n.x, n.y])),
      );
      expect(again.shelf).toEqual(placed.shelf);
    }
  });

  it('sizes a disc by the square root of its lines, clamped to 8–22px at zoom 1', () => {
    expect(discRadius(0)).toBe(8);
    expect(discRadius(1)).toBe(8);
    expect(discRadius(16)).toBe(14);
    expect(discRadius(36)).toBe(21);
    expect(discRadius(400)).toBe(22);
  });

  it('knows a vault kind from its id', () => {
    expect(vaultKind('org')).toBe('org');
    expect(vaultKind('eng')).toBe('org');
    expect(vaultKind('team/platform')).toBe('team');
    expect(vaultKind('person/ada')).toBe('person');
    expect(vaultKind('agent/cursor-ada')).toBe('agent');
  });
});

describe('the camera', () => {
  const viewport = { width: 1000, height: 600 };

  it('zooms toward the pointer: the world point under it stays put', () => {
    const camera = { x: 120, y: -40, zoom: 0.8 };
    const at = { x: 730, y: 140 };
    const before = screenToWorld(camera, viewport, at.x, at.y);
    const zoomed = zoomAt(camera, viewport, 1.6, at);
    const after = worldToScreen(zoomed, viewport, before.x, before.y);
    expect(zoomed.zoom).toBeCloseTo(1.28);
    expect(after.x).toBeCloseTo(at.x);
    expect(after.y).toBeCloseTo(at.y);
  });

  it('keeps zoom between 0.15 and 4', () => {
    const camera = { x: 0, y: 0, zoom: 1 };
    expect(zoomAt(camera, viewport, 100).zoom).toBe(MAX_ZOOM);
    expect(zoomAt(camera, viewport, 0.001).zoom).toBe(MIN_ZOOM);
  });

  it('pans with the hand: content moves the way the pointer does', () => {
    const camera = { x: 0, y: 0, zoom: 2 };
    const moved = panBy(camera, 100, -50);
    expect(worldToScreen(moved, viewport, 0, 0)).toEqual({ x: 600, y: 250 });
  });

  it('fits every island with 32px of sea', () => {
    const { layout } = worldOf();
    const camera = fitBounds(layout.bounds, viewport);
    const topLeft = worldToScreen(camera, viewport, layout.bounds.minX, layout.bounds.minY);
    const bottomRight = worldToScreen(camera, viewport, layout.bounds.maxX, layout.bounds.maxY);
    expect(Math.min(topLeft.x, topLeft.y)).toBeGreaterThanOrEqual(FIT_MARGIN - 0.01);
    expect(
      Math.max(viewport.width - bottomRight.x, viewport.height - bottomRight.y),
    ).toBeGreaterThanOrEqual(FIT_MARGIN - 0.01);
    // One side touches the margin exactly: the zoom is as large as fits.
    expect(
      Math.min(
        topLeft.x,
        topLeft.y,
        viewport.width - bottomRight.x,
        viewport.height - bottomRight.y,
      ),
    ).toBeCloseTo(FIT_MARGIN, 3);
  });

  it('flies along the spec easing and lands where it was going', () => {
    const a = { x: 0, y: 0, zoom: 0.5 };
    const b = { x: 100, y: 50, zoom: 2 };
    expect(interpolate(a, b, 0)).toEqual(a);
    const end = interpolate(a, b, 1);
    expect(end.x).toBeCloseTo(100);
    expect(end.zoom).toBeCloseTo(2);
    expect(interpolate(a, b, 0.5).x).toBeGreaterThan(40);
  });
});

describe('the scrubber ticks', () => {
  const ticks = ['2026-01-05', '2026-02-10', '2026-03-01'];
  it('puts Now past the last tick and a date on the last tick at or before it', () => {
    expect(tickIndex(ticks, null)).toBe(3);
    expect(tickIndex(ticks, '2026-02-10')).toBe(1);
    expect(tickIndex(ticks, '2026-02-20')).toBe(1);
    expect(tickIndex(ticks, '2026-02-20T10:00:00Z')).toBe(1);
    expect(tickIndex(ticks, '2025-12-01')).toBe(0);
  });
});
